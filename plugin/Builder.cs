// Designer changes for SP2Link. Every command calls the designer's own functions, the ones its
// part list, move tool and Load menu use, so the game itself creates, places and connects parts:
//   add-part   new part from the designer's part list (DesignerTools.AddPart without the mouse drag)
//   attach     line a part's attach point up with another part's and connect them (the game's snap)
//   connect    connect two attach points without moving anything
//   move       the move/rotate tool (MovePartTool.SetPartPosition / RotatePart)
//   delete     Designer.DeletePart
//   select     select a part, so its properties show in the designer
//   load-xml   replace the designer's craft with a craft XML (Designer.LoadXml, as the Load menu does)
//   undo       Designer.Undo (Ctrl+Z)
// Every change records a designer undo step named "MCP: …" and a line in the BepInEx log. Nothing works
// outside the designer, or when other players are connected or this game is a guest in someone else's.
// Positions and rotations are in craft coordinates (metres, Euler degrees), as in craft files.

using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Reflection;
using System.Text;
using System.Xml.Linq;
using UnityEngine;

namespace SP2Link
{
    internal static class Builder
    {
        public static bool AllowChanges = true;
        public static BepInEx.Logging.ManualLogSource Log;

        private const BindingFlags Any = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance | BindingFlags.Static;
        private const string DesignerType = "Assets.Scripts.Design.Designer";

        private sealed class Ctx
        {
            public object Designer;
            public object AircraftScript;
            public object Assembly;
            public Transform Root;
        }

        // ------------------------------------------------------------------ reflection helpers

        private static PropertyInfo FindProperty(Type t, string name)
        {
            for (Type x = t; x != null; x = x.BaseType)
            {
                PropertyInfo p = x.GetProperty(name, Any | BindingFlags.DeclaredOnly);
                if (p != null && p.GetIndexParameters().Length == 0)
                {
                    return p;
                }
            }
            return null;
        }

        private static object Get(object o, string name)
        {
            PropertyInfo p = FindProperty(o.GetType(), name);
            if (p == null)
            {
                throw new LinkError("This game version has no " + o.GetType().Name + "." + name + ".");
            }
            return Unwrap(() => p.GetValue(o, null));
        }

        private static void Set(object o, string name, object value)
        {
            PropertyInfo p = FindProperty(o.GetType(), name);
            MethodInfo setter = p == null ? null : p.GetSetMethod(true);
            if (setter == null)
            {
                throw new LinkError("This game version can't set " + o.GetType().Name + "." + name + ".");
            }
            Unwrap(() => setter.Invoke(o, new[] { value }));
        }

        private static object Call(object target, string name, params object[] args)
        {
            Type type = target as Type ?? target.GetType();
            object instance = target is Type ? null : target;
            foreach (MethodInfo m in type.GetMethods(Any))
            {
                if (m.Name != name)
                {
                    continue;
                }
                ParameterInfo[] ps = m.GetParameters();
                if (ps.Length != args.Length)
                {
                    continue;
                }
                bool fits = true;
                for (int i = 0; i < ps.Length && fits; i++)
                {
                    fits = args[i] == null ? !ps[i].ParameterType.IsValueType : ps[i].ParameterType.IsInstanceOfType(args[i]);
                }
                if (fits)
                {
                    return Unwrap(() => m.Invoke(instance, args));
                }
            }
            throw new LinkError("This game version has no " + type.Name + "." + name + " taking " + args.Length + " argument(s).");
        }

        private static object Unwrap(Func<object> f)
        {
            try
            {
                return f();
            }
            catch (TargetInvocationException e)
            {
                Exception inner = e.InnerException ?? e;
                throw new LinkError("The game refused: " + inner.GetType().Name + ": " + inner.Message);
            }
        }

        private static List<object> Items(object enumerable)
        {
            var list = new List<object>();
            if (enumerable is IEnumerable seq)
            {
                foreach (object x in seq)
                {
                    list.Add(x);
                }
            }
            return list;
        }

        // ------------------------------------------------------------------ context and guards

        private static Ctx Open(bool change)
        {
            if (change && !AllowChanges)
            {
                throw new LinkError("Designer changes are turned off (BepInEx/config/sp2link.cfg, AllowDesignerChanges).");
            }
            object designer = Reader.Resolve(DesignerType + "::Instance").Value;
            if (Reader.IsNull(designer))
            {
                throw new LinkError("The designer isn't open.");
            }
            object aircraft = Get(designer, "Aircraft");
            if (Reader.IsNull(aircraft))
            {
                throw new LinkError("The designer has no craft loaded yet.");
            }
            if (change)
            {
                GuardMultiplayer();
            }
            return new Ctx
            {
                Designer = designer,
                AircraftScript = aircraft,
                Assembly = Get(Get(aircraft, "Aircraft"), "Assembly"),
                Root = ((Component)aircraft).transform,
            };
        }

        // Multiplayer means other players are connected, or this game is (becoming) a guest in someone
        // else's session. No session at all (the standalone designer) and single player (a local host with
        // only local players) are fine.
        public static bool IsMultiplayer(int remotePlayers, int players, bool isServer, bool connectingAsClient)
        {
            return remotePlayers > 0 || connectingAsClient || (players > 0 && !isServer);
        }

        private static void GuardMultiplayer()
        {
            Type t;
            try
            {
                t = Reader.FindType("Assets.Scripts.Multiplayer.NetworkGameManager");
            }
            catch (LinkError)
            {
                return; // no multiplayer code in this game version
            }
            object manager = UnityEngine.Object.FindFirstObjectByType(t);
            if (Reader.IsNull(manager))
            {
                return;
            }
            FieldInfo remote = t.GetField("_remotePlayers", Any);
            FieldInfo all = t.GetField("_players", Any);
            FieldInfo connecting = t.GetField("_shouldConnectAsClient", Any);
            PropertyInfo server = FindProperty(t, "IsServer");
            if (remote == null || all == null || connecting == null || server == null)
            {
                throw new LinkError("Can't tell whether this is a multiplayer session (the game changed), so I won't change anything.");
            }
            int remoteCount = (remote.GetValue(manager) as ICollection)?.Count ?? 0;
            int count = (all.GetValue(manager) as ICollection)?.Count ?? 0;
            if (IsMultiplayer(remoteCount, count, (bool)server.GetValue(manager, null), (bool)connecting.GetValue(manager)))
            {
                throw new LinkError("This is a multiplayer session, so the live link won't change anything.");
            }
        }

        private static void Changed(Ctx c, string what)
        {
            Physics.SyncTransforms();
            Call(c.Designer, "SetAircraftStructureChanged");
            Call(c.Designer, "CreateUndoStep", "MCP: " + what, null);
            Log?.LogInfo("Designer change: " + what);
        }

        private static object PartScriptById(Ctx c, int id)
        {
            foreach (object pd in Items(Get(c.Assembly, "Parts")))
            {
                if ((int)Get(pd, "Id") == id)
                {
                    object ps = Get(pd, "PartScript");
                    if (Reader.IsNull(ps))
                    {
                        throw new LinkError("Part " + id + " has no object in the designer.");
                    }
                    return ps;
                }
            }
            throw new LinkError("There's no part " + id + " in the designer's craft.");
        }

        private static object AttachPoint(object partScript, int id, int partId)
        {
            var have = new List<string>();
            foreach (object aps in Items(Get(partScript, "AttachPointScripts")))
            {
                int apId = (int)Get(Get(aps, "AttachPoint"), "Id");
                if (apId == id)
                {
                    return aps;
                }
                have.Add(apId.ToString(CultureInfo.InvariantCulture));
            }
            throw new LinkError("Part " + partId + " has no attach point " + id + ". It has: " + string.Join(", ", have.ToArray()) + ".");
        }

        private static bool HasConnections(object partScript)
        {
            return Items(Get(Get(partScript, "Part"), "PartConnections")).Count > 0;
        }

        // ------------------------------------------------------------------ request values

        private static int Int(Dictionary<string, object> body, string key)
        {
            object v;
            if (!body.TryGetValue(key, out v) || !(v is double))
            {
                throw new LinkError("Give '" + key + "' as a number.");
            }
            return (int)(double)v;
        }

        private static float Float(Dictionary<string, object> body, string key, float fallback)
        {
            object v;
            if (!body.TryGetValue(key, out v) || v == null)
            {
                return fallback;
            }
            if (!(v is double))
            {
                throw new LinkError("'" + key + "' must be a number.");
            }
            return (float)(double)v;
        }

        private static Vector3? Vec(Dictionary<string, object> body, string key)
        {
            object v;
            if (!body.TryGetValue(key, out v) || v == null)
            {
                return null;
            }
            var list = v as List<object>;
            if (list == null || list.Count != 3 || list.Any(x => !(x is double)))
            {
                throw new LinkError("'" + key + "' must be [x, y, z].");
            }
            return new Vector3((float)(double)list[0], (float)(double)list[1], (float)(double)list[2]);
        }

        // ------------------------------------------------------------------ describing parts

        private static string PartTypeName(object partData)
        {
            object pt = Get(partData, "PartType");
            foreach (string n in new[] { "PartTypeId", "Id", "Name" })
            {
                PropertyInfo p = FindProperty(pt.GetType(), n);
                if (p != null && p.GetValue(pt, null) is string s)
                {
                    return s;
                }
            }
            return pt.ToString();
        }

        private static void WriteVec(StringBuilder sb, Vector3 v)
        {
            Reader.Write(sb, v, 0, 1);
        }

        // id, type, name, craft-space position and rotation, attach points (craft-space position and
        // outward normal, free or not, surface or not) and which parts it's connected to.
        public static void WritePart(StringBuilder sb, object partScript, Transform root)
        {
            object pd = Get(partScript, "Part");
            int id = (int)Get(pd, "Id");
            Transform t = ((Component)partScript).transform;
            sb.Append("{\"id\":").Append(id.ToString(CultureInfo.InvariantCulture));
            sb.Append(",\"partType\":").Append(Json.Quote(PartTypeName(pd)));
            sb.Append(",\"name\":").Append(Json.Quote(Get(pd, "Name") as string));
            sb.Append(",\"position\":");
            WriteVec(sb, root.InverseTransformPoint(t.position));
            sb.Append(",\"rotation\":");
            WriteVec(sb, (Quaternion.Inverse(root.rotation) * t.rotation).eulerAngles);
            sb.Append(",\"attachPoints\":[");
            bool first = true;
            foreach (object aps in Items(Get(partScript, "AttachPointScripts")))
            {
                object apd = Get(aps, "AttachPoint");
                if (!first)
                {
                    sb.Append(',');
                }
                first = false;
                sb.Append("{\"id\":").Append(((int)Get(apd, "Id")).ToString(CultureInfo.InvariantCulture));
                sb.Append(",\"position\":");
                WriteVec(sb, root.InverseTransformPoint(((Component)aps).transform.position));
                sb.Append(",\"normal\":");
                WriteVec(sb, root.InverseTransformDirection((Vector3)Get(aps, "WorldNormal")));
                sb.Append(",\"free\":").Append((bool)Get(apd, "IsAvailable") ? "true" : "false");
                if ((bool)Get(apd, "IsSurfaceAttachPoint"))
                {
                    sb.Append(",\"surface\":true");
                }
                var others = new List<string>();
                foreach (object pc in Items(Get(apd, "PartConnections")))
                {
                    foreach (string side in new[] { "PartA", "PartB" })
                    {
                        object other = Get(pc, side);
                        if (!Reader.IsNull(other) && (int)Get(other, "Id") != id)
                        {
                            others.Add(((int)Get(other, "Id")).ToString(CultureInfo.InvariantCulture));
                        }
                    }
                }
                sb.Append(",\"connectedTo\":[").Append(string.Join(",", others.ToArray())).Append("]}");
            }
            sb.Append("],\"connectedParts\":[");
            var ids = new SortedSet<int>();
            foreach (object pc in Items(Get(pd, "PartConnections")))
            {
                foreach (string side in new[] { "PartA", "PartB" })
                {
                    object other = Get(pc, side);
                    if (!Reader.IsNull(other) && (int)Get(other, "Id") != id)
                    {
                        ids.Add((int)Get(other, "Id"));
                    }
                }
            }
            sb.Append(string.Join(",", ids.Select(x => x.ToString(CultureInfo.InvariantCulture)).ToArray())).Append("]}");
        }

        private static string Result(string what, IEnumerable<object> partScripts, Transform root)
        {
            var sb = new StringBuilder("{\"done\":").Append(Json.Quote(what)).Append(",\"parts\":[");
            bool first = true;
            foreach (object ps in partScripts)
            {
                if (!first)
                {
                    sb.Append(',');
                }
                first = false;
                WritePart(sb, ps, root);
            }
            return sb.Append("]}").ToString();
        }

        // ------------------------------------------------------------------ commands

        public static string PartInfo(Dictionary<string, object> body)
        {
            Ctx c = Open(false);
            var ids = new List<int>();
            object v;
            if (body.TryGetValue("parts", out v) && v is List<object> list)
            {
                ids.AddRange(list.OfType<double>().Select(d => (int)d));
            }
            else
            {
                ids.Add(Int(body, "part"));
            }
            return Result("part info", ids.Select(id => PartScriptById(c, id)), c.Root);
        }

        public static string AddPart(Dictionary<string, object> body)
        {
            Ctx c = Open(true);
            string name = Json.GetString(body, "part", null);
            if (string.IsNullOrEmpty(name))
            {
                throw new LinkError("Give 'part': a name from the designer's part list, e.g. 'Fuselage'.");
            }
            Vector3 position = Vec(body, "position") ?? Vector3.zero;
            Vector3 rotation = Vec(body, "rotation") ?? Vector3.zero;

            object designerPart = null;
            var close = new List<string>();
            foreach (object dp in Items(Get(Get(c.Designer, "PartList"), "Parts")))
            {
                string n = Get(dp, "Name") as string ?? "";
                if (string.Equals(n, name, StringComparison.OrdinalIgnoreCase))
                {
                    designerPart = dp;
                    break;
                }
                if (n.IndexOf(name, StringComparison.OrdinalIgnoreCase) >= 0)
                {
                    close.Add(n);
                }
            }
            if (designerPart == null)
            {
                throw new LinkError("No part called '" + name + "' in the designer's part list."
                                    + (close.Count > 0 ? " Close: " + string.Join(", ", close.Take(12).ToArray()) + "." : ""));
            }

            // As DesignerTools.AddPart does, minus the mouse drag.
            Type assemblyType = Reader.FindType("Assets.Scripts.Craft.Parts.Assembly");
            Type contextType = Reader.FindType("Assets.Scripts.Craft.CraftLoadContext");
            Type infoType = Reader.FindType("Assets.Scripts.Craft.Parts.PartData+PartCreationInfo");
            object info = Activator.CreateInstance(infoType);
            Set(info, "CreateHingeJoints", false);
            Set(info, "IsRigidBodyKinematic", true);
            Set(info, "CreateRigidBody", false);
            Set(info, "EnableWingScript", false);
            ConstructorInfo ctor = assemblyType.GetConstructors(Any).FirstOrDefault(k =>
            {
                ParameterInfo[] ps = k.GetParameters();
                return ps.Length == 3 && ps[0].ParameterType == typeof(XElement) && ps[2].ParameterType == contextType;
            });
            if (ctor == null)
            {
                throw new LinkError("This game version has no Assembly(XElement, int, CraftLoadContext).");
            }
            object assembly = Unwrap(() => ctor.Invoke(new[] { Get(designerPart, "AssemblyElement"), Get(designerPart, "XmlVersion"), Enum.ToObject(contextType, 2) }));
            object symmetry = Get(c.Designer, "Symmetry");
            bool noSymmetry = (bool)Get(symmetry, "SymmetryDisabledForNewParts");
            List<object> newParts = Items(Get(assembly, "Parts"));
            if (newParts.Count == 0)
            {
                throw new LinkError("'" + name + "' has no parts.");
            }
            if (noSymmetry)
            {
                foreach (object pd in newParts)
                {
                    Set(pd, "SymmetryDisabled", true);
                }
            }
            Call(assembly, "CreateGameObjects", c.AircraftScript, info, Get(c.AircraftScript, "Children"));

            // Place the group rigidly: its first part goes to 'position', the rest keep their layout.
            var scripts = newParts.Select(pd => Get(pd, "PartScript")).ToList();
            Transform firstT = ((Component)scripts[0]).transform;
            Vector3 origin = firstT.position;
            Quaternion turn = c.Root.rotation * Quaternion.Euler(rotation);
            Vector3 target = c.Root.TransformPoint(position);
            var layout = scripts.Select(ps => ((Component)ps).transform).Select(t => new { t, rel = t.position - origin, rot = t.rotation }).ToList();
            foreach (var item in layout)
            {
                item.t.position = target + turn * item.rel;
                item.t.rotation = turn * item.rot;
            }
            foreach (object ps in scripts)
            {
                Call(ps, "OnPartAdded");
            }
            Call(c.Assembly, "Absorb", assembly);
            Changed(c, "add " + Get(designerPart, "Name") + " (part " + Get(newParts[0], "Id") + ")");
            return Result("added " + scripts.Count + " part(s)", scripts, c.Root);
        }

        // Move 'part' so its attach point meets the target's (facing it), then connect them.
        public static string Attach(Dictionary<string, object> body, bool move)
        {
            Ctx c = Open(true);
            int partId = Int(body, "part");
            int targetId = Int(body, "target");
            if (partId == targetId)
            {
                throw new LinkError("A part can't attach to itself.");
            }
            object ps = PartScriptById(c, partId);
            object target = PartScriptById(c, targetId);
            object ap = AttachPoint(ps, Int(body, "attach_point"), partId);
            object tap = AttachPoint(target, Int(body, "target_attach_point"), targetId);
            object apd = Get(ap, "AttachPoint");
            object tapd = Get(tap, "AttachPoint");
            if (!(bool)Get(apd, "IsAvailable"))
            {
                throw new LinkError("Attach point " + Get(apd, "Id") + " on part " + partId + " is already in use.");
            }
            if (!(bool)Get(tapd, "IsAvailable") && !(bool)Get(tapd, "IsSurfaceAttachPoint"))
            {
                throw new LinkError("Attach point " + Get(tapd, "Id") + " on part " + targetId + " is already in use.");
            }
            bool fits = (bool)Call(tapd, "CanReceive", apd) || (bool)Call(apd, "CanReceive", tapd);
            if (!fits)
            {
                throw new LinkError("Those attach points don't fit together (types " + Get(apd, "SeekType") + "/" + Get(apd, "ReceiveType")
                                    + " and " + Get(tapd, "SeekType") + "/" + Get(tapd, "ReceiveType") + ").");
            }

            if (move)
            {
                if (HasConnections(ps))
                {
                    throw new LinkError("Part " + partId + " is already connected to other parts, so moving it would tear it off. "
                                        + "Use connect (no move), move, or delete and add it again.");
                }
                Transform t = ((Component)ps).transform;
                Transform apT = ((Component)ap).transform;
                Vector3 targetNormal = (Vector3)Get(tap, "WorldNormal");
                Vector3? at = Vec(body, "at");
                Vector3 targetPoint = at.HasValue ? c.Root.TransformPoint(at.Value) : ((Component)tap).transform.position;
                if (!Json.GetBool(body, "keep_rotation", false))
                {
                    Vector3 normal = (Vector3)Get(ap, "WorldNormal");
                    t.rotation = Quaternion.FromToRotation(normal, -targetNormal) * t.rotation;
                    float roll = Float(body, "roll", 0f);
                    if (Math.Abs(roll) > 1e-4f)
                    {
                        t.rotation = Quaternion.AngleAxis(roll, targetNormal) * t.rotation;
                    }
                }
                t.position += targetPoint - apT.position;
                Physics.SyncTransforms();
            }

            MethodInfo connect = Reader.FindType("Assets.Scripts.Design.Tools.MovePartTool").GetMethod("ConnectPartToAttachPoint", Any);
            if (connect == null || connect.GetParameters().Length != 5)
            {
                throw new LinkError("This game version has no MovePartTool.ConnectPartToAttachPoint.");
            }
            object symmetricParts = Activator.CreateInstance(connect.GetParameters()[4].ParameterType);
            Unwrap(() => connect.Invoke(null, new[] { ap, tap, false, false, symmetricParts }));
            Changed(c, (move ? "attach" : "connect") + " part " + partId + " point " + Get(apd, "Id") + " to part " + targetId + " point " + Get(tapd, "Id"));
            return Result(move ? "attached" : "connected", new[] { ps, target }, c.Root);
        }

        public static string Move(Dictionary<string, object> body)
        {
            Ctx c = Open(true);
            int partId = Int(body, "part");
            object ps = PartScriptById(c, partId);
            Vector3? position = Vec(body, "position");
            Vector3? rotation = Vec(body, "rotation");
            if (!position.HasValue && !rotation.HasValue)
            {
                throw new LinkError("Give 'position' and/or 'rotation'.");
            }
            bool singlePart = !Json.GetBool(body, "with_attached", true);
            object tool = Get(Get(c.Designer, "Tools"), "MovePartTool");
            if (rotation.HasValue)
            {
                Call(tool, "RotatePart", ps, c.Root.rotation * Quaternion.Euler(rotation.Value), singlePart, true, false, "MCP: rotate part " + partId);
            }
            if (position.HasValue)
            {
                Call(tool, "SetPartPosition", ps, c.Root.TransformPoint(position.Value), singlePart, false);
            }
            Changed(c, "move part " + partId);
            return Result("moved", new[] { ps }, c.Root);
        }

        public static string Delete(Dictionary<string, object> body)
        {
            Ctx c = Open(true);
            int partId = Int(body, "part");
            object ps = PartScriptById(c, partId);
            if (ReferenceEquals(Get(c.AircraftScript, "MainCockpit"), ps))
            {
                throw new LinkError("Part " + partId + " is the craft's main cockpit; I won't delete it.");
            }
            Call(c.Designer, "DeletePart", ps, Json.GetBool(body, "with_mirrored", false));
            Changed(c, "delete part " + partId);
            return "{\"done\":\"deleted part " + partId.ToString(CultureInfo.InvariantCulture) + "\",\"parts\":[]}";
        }

        public static string Select(Dictionary<string, object> body)
        {
            Ctx c = Open(false);
            object ps = PartScriptById(c, Int(body, "part"));
            Call(c.Designer, "SelectPart", ps);
            return Result("selected", new[] { ps }, c.Root);
        }

        public static string LoadXml(Dictionary<string, object> body)
        {
            Ctx c = Open(true);
            string xml = Json.GetString(body, "xml", null);
            XElement element;
            try
            {
                element = XElement.Parse(xml ?? "");
            }
            catch (Exception e)
            {
                throw new LinkError("That isn't valid XML: " + e.Message);
            }
            if (element.Name.LocalName != "Aircraft")
            {
                throw new LinkError("Expected an <Aircraft> craft, got <" + element.Name.LocalName + ">.");
            }
            // Dry run first: LoadXml removes the current craft before building the new one, so make sure
            // the game can read this one (and has all its parts) before letting it.
            Type dataType = Reader.FindType("Assets.Scripts.Craft.AircraftData");
            Type contextType = Reader.FindType("Assets.Scripts.Craft.CraftLoadContext");
            ConstructorInfo ctor = dataType.GetConstructors(Any).FirstOrDefault(k =>
            {
                ParameterInfo[] ps = k.GetParameters();
                return ps.Length == 2 && ps[0].ParameterType == typeof(XElement) && ps[1].ParameterType == contextType;
            });
            if (ctor == null)
            {
                throw new LinkError("This game version has no AircraftData(XElement, CraftLoadContext).");
            }
            object data = Unwrap(() => ctor.Invoke(new object[] { new XElement(element), Enum.ToObject(contextType, 2) }));
            List<object> missing = Items(Get(Get(data, "Assembly"), "MissingParts"));
            if (missing.Count > 0)
            {
                throw new LinkError("The game doesn't have these part types: " + string.Join(", ", missing.Select(m => m.ToString()).Take(10).ToArray()));
            }
            Call(c.Designer, "LoadXml", element, false);
            Ctx after = Open(false);
            int count = Items(Get(after.Assembly, "Parts")).Count;
            Call(after.Designer, "CreateUndoStep", "MCP: load craft", null);
            Log?.LogInfo("Designer change: load craft '" + element.Attribute("name")?.Value + "' (" + count + " parts)");
            return "{\"done\":\"loaded\",\"name\":" + Json.Quote(element.Attribute("name")?.Value) + ",\"partCount\":" + count.ToString(CultureInfo.InvariantCulture) + "}";
        }

        public static string Undo(Dictionary<string, object> body)
        {
            Ctx c = Open(true);
            Call(c.Designer, "Undo");
            Log?.LogInfo("Designer change: undo");
            return "{\"done\":\"undo started; it finishes within a frame or two\"}";
        }
    }
}

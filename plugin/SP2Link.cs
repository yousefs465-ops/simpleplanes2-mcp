// SP2Link: the in-game half of the SimplePlanes 2 live link.
//
// It runs a local server (see LinkServer.cs) that the MCP server uses to read the game's state (which
// screen is open, flight data, the craft in the designer, screenshots) and to build in
// the designer through the designer's own functions (Builder.cs). Reading never changes the game: values
// are read through property getters and fields. Designer changes can be turned off in the config file.

using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using BepInEx;
using BepInEx.Configuration;
using UnityEngine;
using UnityEngine.SceneManagement;

[assembly: System.Runtime.CompilerServices.InternalsVisibleTo("SP2LinkHarness")]

namespace SP2Link
{
    [BepInPlugin(PluginGuid, "SP2Link", PluginVersion)]
    public sealed class SP2LinkPlugin : BaseUnityPlugin
    {
        public const string PluginGuid = "sp2link";
        public const string PluginVersion = "0.4.0";

        private const string DesignerType = "Assets.Scripts.Design.Designer";
        private const string FlightType = "Assets.Scripts.Flight.FlightSceneScript";
        private const string GameStateType = "Assets.Scripts.GameState";

        private ConfigEntry<bool> _enabled;
        private ConfigEntry<bool> _allowChanges;
        private LinkServer _server;
        private readonly Queue<Job> _jobs = new Queue<Job>();
        private readonly object _jobsLock = new object();

        private volatile string _statusJson = "{}";
        private long _lastFrameTicks;
        private float _nextStatusTime;

        private void Awake()
        {
            _enabled = Config.Bind("LiveLink", "Enabled", true,
                "Run the local server that lets the MCP server see the game's state.");
            _allowChanges = Config.Bind("LiveLink", "AllowDesignerChanges", true,
                "Let the MCP server build in the designer (add, attach, move and delete parts, load crafts). Never in multiplayer.");
            Builder.AllowChanges = _allowChanges.Value;
            Builder.Log = Logger;
            Logger.LogInfo("SP2Link " + PluginVersion + " loaded. Game " + Application.version + ", Unity " + Application.unityVersion
                           + ", " + SystemInfo.operatingSystem + ", running " + DescribeArchitecture()
                           + ". Keeps running in background: " + (Application.runInBackground ? "yes" : "no") + ".");

            foreach (string name in new[] { GameStateType, FlightType, "Assets.Scripts.Craft.AircraftScript", DesignerType,
                                             "Assets.Scripts.Craft.AircraftData", "Assets.Scripts.Scenes.SceneManager" })
            {
                bool ok;
                try
                {
                    ok = Reader.FindType(name) != null;
                }
                catch (LinkError)
                {
                    ok = false;
                }
                if (!ok)
                {
                    Logger.LogWarning("Game type missing (a game update may have changed it): " + name);
                }
            }

            SceneManager.sceneLoaded += OnSceneLoaded;

            if (!_enabled.Value)
            {
                Logger.LogInfo("Live link is turned off in BepInEx/config/" + PluginGuid + ".cfg.");
                return;
            }
            try
            {
                string file = Path.Combine(Path.Combine(Paths.BepInExRootPath, "SP2Link"), "connection.json");
                _server = new LinkServer(file, Enqueue, StatusForServer);
                _server.Start(PluginVersion);
                Logger.LogInfo("Live link listening on 127.0.0.1:" + _server.Port + " (this computer only; designer changes "
                               + (Builder.AllowChanges ? "allowed" : "off") + ").");
            }
            catch (Exception e)
            {
                Logger.LogError("Live link couldn't start: " + e);
                _server = null;
            }
            SafeUpdateStatus();
        }

        private void OnDestroy()
        {
            SceneManager.sceneLoaded -= OnSceneLoaded;
            StopServer();
            Logger.LogInfo("SP2Link stopped.");
        }

        private void OnApplicationQuit()
        {
            StopServer();
        }

        private void StopServer()
        {
            if (_server != null)
            {
                _server.Stop();
                _server = null;
            }
        }

        private void OnSceneLoaded(Scene scene, LoadSceneMode mode)
        {
            Logger.LogInfo("Scene loaded: " + scene.name + " (" + mode + ")");
            _nextStatusTime = 0f;
        }

        private void OnApplicationFocus(bool focused)
        {
            _nextStatusTime = 0f;
        }

        // ------------------------------------------------------------------ main-thread work

        private void Enqueue(Job job)
        {
            lock (_jobsLock)
            {
                _jobs.Enqueue(job);
            }
        }

        private void Update()
        {
            System.Threading.Interlocked.Exchange(ref _lastFrameTicks, DateTime.UtcNow.Ticks);
            if (Time.unscaledTime >= _nextStatusTime)
            {
                SafeUpdateStatus();
                _nextStatusTime = Time.unscaledTime + 0.25f;
            }
            for (int n = 0; n < 20; n++)
            {
                Job job;
                lock (_jobsLock)
                {
                    if (_jobs.Count == 0)
                    {
                        break;
                    }
                    job = _jobs.Dequeue();
                }
                if (job.Abandoned)
                {
                    continue;
                }
                if (job.EndOfFrame)
                {
                    StartCoroutine(RunAtEndOfFrame(job));
                }
                else
                {
                    Run(job);
                }
            }
        }

        private IEnumerator RunAtEndOfFrame(Job job)
        {
            yield return new WaitForEndOfFrame();
            Run(job);
        }

        private void Run(Job job)
        {
            try
            {
                switch (job.Route)
                {
                    case "read":
                        job.Result = HandleRead(job.Body);
                        break;
                    case "inspect":
                        job.Result = HandleInspect(job.Body);
                        break;
                    case "craft-xml":
                        job.Result = HandleCraftXml(job.Body);
                        break;
                    case "screenshot":
                        job.Result = HandleScreenshot(job.Body);
                        break;
                    case "part-info":
                        job.Result = Builder.PartInfo(job.Body);
                        break;
                    case "designer/add-part":
                        job.Result = Builder.AddPart(job.Body);
                        break;
                    case "designer/attach":
                        job.Result = Builder.Attach(job.Body, true);
                        break;
                    case "designer/connect":
                        job.Result = Builder.Attach(job.Body, false);
                        break;
                    case "designer/move":
                        job.Result = Builder.Move(job.Body);
                        break;
                    case "designer/delete":
                        job.Result = Builder.Delete(job.Body);
                        break;
                    case "designer/select":
                        job.Result = Builder.Select(job.Body);
                        break;
                    case "designer/load-xml":
                        job.Result = Builder.LoadXml(job.Body);
                        break;
                    case "designer/undo":
                        job.Result = Builder.Undo(job.Body);
                        break;
                    default:
                        job.Status = 404;
                        job.Result = Json.Error("Unknown request.");
                        break;
                }
            }
            catch (LinkError e)
            {
                job.Status = 400;
                job.Result = Json.Error(e.Message);
            }
            catch (Exception e)
            {
                job.Status = 500;
                job.Result = Json.Error(e.GetType().Name + ": " + e.Message);
                Logger.LogWarning("Request '" + job.Route + "' failed: " + e);
            }
            finally
            {
                job.Done.Set();
            }
        }

        // ------------------------------------------------------------------ status

        private string StatusForServer()
        {
            double age = (DateTime.UtcNow.Ticks - System.Threading.Interlocked.Read(ref _lastFrameTicks)) / (double)TimeSpan.TicksPerSecond;
            var sb = new StringBuilder();
            sb.Append("{\"secondsSinceLastFrame\":");
            Json.WriteNumber(sb, Math.Round(age, 2));
            sb.Append(",\"state\":").Append(_statusJson).Append('}');
            return sb.ToString();
        }

        private bool _statusErrorLogged;

        // The status snapshot must never stop the plugin: log the first failure and carry on.
        private void SafeUpdateStatus()
        {
            try
            {
                UpdateStatus();
            }
            catch (Exception e)
            {
                if (!_statusErrorLogged)
                {
                    _statusErrorLogged = true;
                    Logger.LogWarning("Couldn't build the status snapshot (will keep trying): " + e);
                }
            }
        }

        private void UpdateStatus()
        {
            var sb = new StringBuilder();
            sb.Append("{\"plugin\":").Append(Json.Quote(PluginVersion));
            sb.Append(",\"gameVersion\":").Append(Json.Quote(Application.version));
            sb.Append(",\"unity\":").Append(Json.Quote(Application.unityVersion));
            sb.Append(",\"activeScene\":").Append(Json.Quote(SceneManager.GetActiveScene().name));
            sb.Append(",\"loadedScenes\":[");
            for (int i = 0; i < SceneManager.sceneCount; i++)
            {
                if (i > 0)
                {
                    sb.Append(',');
                }
                sb.Append(Json.Quote(SceneManager.GetSceneAt(i).name));
            }
            sb.Append("],\"focused\":").Append(Application.isFocused ? "true" : "false");
            sb.Append(",\"runInBackground\":").Append(Application.runInBackground ? "true" : "false");
            sb.Append(",\"designerChanges\":").Append(Builder.AllowChanges ? "true" : "false");
            sb.Append(",\"frame\":").Append(Time.frameCount.ToString(CultureInfo.InvariantCulture));
            sb.Append(",\"timeScale\":");
            Json.WriteNumber(sb, Time.timeScale);
            sb.Append(",\"flightScene\":").Append(InstanceExists(FlightType) ? "true" : "false");
            sb.Append(",\"designer\":").Append(InstanceExists(DesignerType) ? "true" : "false");
            sb.Append(",\"gameState\":");
            try
            {
                Reader.Target gs = Reader.Resolve(GameStateType + "::Instance");
                if (Reader.IsNull(gs.Value))
                {
                    sb.Append("null");
                }
                else
                {
                    sb.Append('{');
                    bool first = true;
                    foreach (string p in new[] { "IsPaused", "IsInDesigner", "IsInLevel", "CurrentLevelName", "CurrentMapName" })
                    {
                        if (!first)
                        {
                            sb.Append(',');
                        }
                        first = false;
                        sb.Append(Json.Quote(p)).Append(':');
                        string path = GameStateType + "::Instance." + p;
                        Reader.WriteSafely(sb, () => Reader.Resolve(path).Value, 0, 10);
                    }
                    sb.Append('}');
                }
            }
            catch (Exception)
            {
                sb.Append("null");
            }
            sb.Append('}');
            _statusJson = sb.ToString();
        }

        private static bool InstanceExists(string typeName)
        {
            try
            {
                return !Reader.IsNull(Reader.Resolve(typeName + "::Instance").Value);
            }
            catch (Exception)
            {
                return false;
            }
        }

        // ------------------------------------------------------------------ handlers

        private static string HandleRead(Dictionary<string, object> body)
        {
            List<string> paths = Json.GetStrings(body, "paths");
            if (paths.Count == 0)
            {
                throw new LinkError("Give at least one path in 'paths'.");
            }
            if (paths.Count > 300)
            {
                throw new LinkError("At most 300 paths at a time.");
            }
            int depth = Json.GetInt(body, "depth", 0, 0, 4);
            int limit = Json.GetInt(body, "limit", 50, 1, 500);
            var sb = new StringBuilder("{\"values\":[");
            for (int i = 0; i < paths.Count; i++)
            {
                if (i > 0)
                {
                    sb.Append(',');
                }
                sb.Append("{\"path\":").Append(Json.Quote(paths[i]));
                Reader.Target target;
                try
                {
                    target = Reader.Resolve(paths[i]);
                }
                catch (LinkError e)
                {
                    sb.Append(",\"error\":").Append(Json.Quote(e.Message)).Append('}');
                    continue;
                }
                if (target.StaticType != null)
                {
                    sb.Append(",\"error\":").Append(Json.Quote("That names the type " + target.StaticType.FullName
                                                              + "; add ::Member (for example ::Instance), or use inspect.")).Append('}');
                    continue;
                }
                sb.Append(",\"value\":");
                object value = target.Value;
                Reader.WriteSafely(sb, () => value, depth, limit);
                sb.Append('}');
            }
            sb.Append("]}");
            return sb.ToString();
        }

        private static string HandleInspect(Dictionary<string, object> body)
        {
            string path = Json.GetString(body, "path", null);
            if (string.IsNullOrEmpty(path))
            {
                throw new LinkError("Give a 'path'.");
            }
            bool methods = Json.GetBool(body, "methods", false);
            int limit = Json.GetInt(body, "limit", 300, 1, 2000);

            Reader.Target target = Reader.Resolve(path);
            bool staticOnly = target.StaticType != null;
            object obj = target.Value;
            if (!staticOnly && Reader.IsNull(obj))
            {
                return "{\"path\":" + Json.Quote(path) + ",\"type\":null,\"summary\":\"null\",\"members\":[]}";
            }
            Type type = staticOnly ? target.StaticType : obj.GetType();

            var sb = new StringBuilder();
            sb.Append("{\"path\":").Append(Json.Quote(path));
            sb.Append(",\"type\":").Append(Json.Quote(type.FullName ?? type.Name));
            sb.Append(",\"baseType\":").Append(type.BaseType != null ? Json.Quote(type.BaseType.FullName ?? type.BaseType.Name) : "null");
            sb.Append(",\"summary\":").Append(Json.Quote(staticOnly ? "(static members of " + type.Name + ")" : Reader.Describe(obj)));
            sb.Append(",\"members\":[");
            int count = 0;
            bool truncated = false;
            foreach (MemberInfo m in Reader.ReadableMembers(type, true))
            {
                bool isStatic = Reader.MemberIsStatic(m);
                if (staticOnly && !isStatic)
                {
                    continue;
                }
                if (count >= limit)
                {
                    truncated = true;
                    break;
                }
                if (count++ > 0)
                {
                    sb.Append(',');
                }
                sb.Append("{\"name\":").Append(Json.Quote(m.Name));
                sb.Append(",\"kind\":").Append(m is PropertyInfo ? "\"property\"" : "\"field\"");
                sb.Append(",\"type\":").Append(Json.Quote(Reader.MemberType(m)));
                if (isStatic)
                {
                    sb.Append(",\"static\":true");
                }
                if (!Reader.MemberIsPublic(m))
                {
                    sb.Append(",\"public\":false");
                }
                sb.Append(",\"value\":");
                MemberInfo member = m;
                Reader.WriteSafely(sb, () => Reader.ReadMember(obj, member), 0, 10);
                sb.Append('}');
            }
            sb.Append(']');
            if (methods)
            {
                sb.Append(",\"methods\":[");
                int mc = 0;
                foreach (MethodInfo m in Reader.Methods(type))
                {
                    if (mc >= 400)
                    {
                        break;
                    }
                    if (mc++ > 0)
                    {
                        sb.Append(',');
                    }
                    var sig = new StringBuilder();
                    if (m.IsStatic)
                    {
                        sig.Append("static ");
                    }
                    sig.Append(Reader.FriendlyName(m.ReturnType)).Append(' ').Append(m.Name).Append('(');
                    ParameterInfo[] ps = m.GetParameters();
                    for (int i = 0; i < ps.Length; i++)
                    {
                        if (i > 0)
                        {
                            sig.Append(", ");
                        }
                        sig.Append(Reader.FriendlyName(ps[i].ParameterType)).Append(' ').Append(ps[i].Name);
                    }
                    sig.Append(')');
                    sb.Append(Json.Quote(sig.ToString()));
                }
                sb.Append(']');
            }
            sb.Append(",\"truncated\":").Append(truncated ? "true" : "false").Append('}');
            return sb.ToString();
        }

        private static string HandleCraftXml(Dictionary<string, object> body)
        {
            string source = Json.GetString(body, "source", "designer");
            if (source != "designer")
            {
                throw new LinkError("Only source 'designer' is supported.");
            }
            object designer = Reader.Resolve(DesignerType + "::Instance").Value;
            if (Reader.IsNull(designer))
            {
                throw new LinkError("The designer isn't open.");
            }
            object data = Reader.Resolve(DesignerType + "::Instance.Aircraft.Aircraft").Value;
            if (Reader.IsNull(data))
            {
                throw new LinkError("The designer has no craft loaded yet.");
            }
            // The same call the designer's undo history and the game's autosave make.
            MethodInfo generate = data.GetType().GetMethod("GenerateXml", BindingFlags.Public | BindingFlags.Instance, null,
                                                           new[] { typeof(bool), typeof(bool) }, null);
            if (generate == null)
            {
                throw new LinkError("This game version has no AircraftData.GenerateXml(bool, bool).");
            }
            object xml;
            try
            {
                xml = generate.Invoke(data, new object[] { false, false });
            }
            catch (TargetInvocationException e)
            {
                throw new LinkError("The game couldn't produce the craft XML: " + (e.InnerException ?? e).Message);
            }

            var sb = new StringBuilder("{\"source\":\"designer\",\"selectedPartId\":");
            Reader.WriteSafely(sb, () =>
            {
                object part = Reader.Resolve(DesignerType + "::Instance.SelectedPart").Value;
                return Reader.IsNull(part) ? null : Reader.Resolve(DesignerType + "::Instance.SelectedPart.Part.Id").Value;
            }, 0, 1);
            sb.Append(",\"xml\":").Append(Json.Quote(xml == null ? "" : xml.ToString())).Append('}');
            return sb.ToString();
        }

        private static string HandleScreenshot(Dictionary<string, object> body)
        {
            int maxWidth = Json.GetInt(body, "maxWidth", 1280, 160, 3840);
            int quality = Json.GetInt(body, "quality", 75, 20, 95);
            Texture2D shot = ScreenCapture.CaptureScreenshotAsTexture();
            Texture2D small = null;
            try
            {
                int w = shot.width;
                int h = shot.height;
                Texture2D output = shot;
                if (w > maxWidth)
                {
                    int nw = maxWidth;
                    int nh = Math.Max(1, (int)Math.Round(h * (maxWidth / (double)w)));
                    small = new Texture2D(nw, nh, TextureFormat.RGBA32, false);
                    small.SetPixels32(Downscale(shot.GetPixels32(), w, h, nw, nh));
                    output = small;
                }
                byte[] jpg = ImageConversion.EncodeToJPG(output, quality);
                return "{\"width\":" + output.width.ToString(CultureInfo.InvariantCulture)
                       + ",\"height\":" + output.height.ToString(CultureInfo.InvariantCulture)
                       + ",\"screenWidth\":" + w.ToString(CultureInfo.InvariantCulture)
                       + ",\"screenHeight\":" + h.ToString(CultureInfo.InvariantCulture)
                       + ",\"format\":\"jpeg\",\"data\":\"" + Convert.ToBase64String(jpg) + "\"}";
            }
            finally
            {
                if (small != null)
                {
                    Destroy(small);
                }
                Destroy(shot);
            }
        }

        // Box-filter resize on the CPU, so the result doesn't depend on the game's colour space.
        private static Color32[] Downscale(Color32[] src, int w, int h, int nw, int nh)
        {
            var dst = new Color32[nw * nh];
            for (int y = 0; y < nh; y++)
            {
                int y0 = y * h / nh;
                int y1 = Math.Max(y0 + 1, (y + 1) * h / nh);
                for (int x = 0; x < nw; x++)
                {
                    int x0 = x * w / nw;
                    int x1 = Math.Max(x0 + 1, (x + 1) * w / nw);
                    int r = 0, g = 0, b = 0, n = 0;
                    for (int yy = y0; yy < y1; yy++)
                    {
                        int row = yy * w;
                        for (int xx = x0; xx < x1; xx++)
                        {
                            Color32 c = src[row + xx];
                            r += c.r;
                            g += c.g;
                            b += c.b;
                            n++;
                        }
                    }
                    dst[y * nw + x] = new Color32((byte)(r / n), (byte)(g / n), (byte)(b / n), 255);
                }
            }
            return dst;
        }

        // ------------------------------------------------------------------ helpers

        // sysctl.proc_translated is 1 for a process running under Rosetta, 0 for native.
        [DllImport("libc", EntryPoint = "sysctlbyname")]
        private static extern int SysctlByName(string name, out int value, ref IntPtr size, IntPtr newValue, IntPtr newSize);

        private static string DescribeArchitecture()
        {
            try
            {
                IntPtr size = (IntPtr)sizeof(int);
                int translated;
                if (SysctlByName("sysctl.proc_translated", out translated, ref size, IntPtr.Zero, IntPtr.Zero) == 0)
                {
                    return translated == 1 ? "under Rosetta" : "natively on Apple silicon";
                }
                return "on an unknown architecture";
            }
            catch (Exception)
            {
                return "on an unknown architecture";
            }
        }
    }
}

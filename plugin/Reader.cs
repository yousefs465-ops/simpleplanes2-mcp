// Read-only access to the game's objects by path, e.g.
//   Assets.Scripts.Flight.FlightSceneScript::Instance.LocalPlayer.Aircraft.AirSpeed
//   find:Assets.Scripts.Scenes.SceneManager::CurrentScene
//   GameState::Instance.IsPaused            (short type names work when unique)
//   ...::Instance.LocalPlayer.Aircraft.Parts[0].Name
// Only property getters and fields are read; no game methods are called, so reading can't
// change the game. Must run on Unity's main thread.

using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Reflection;
using System.Text;
using UnityEngine;

namespace SP2Link
{
    internal static class Reader
    {
        private const BindingFlags AllDeclared = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance
                                                 | BindingFlags.Static | BindingFlags.DeclaredOnly;

        // Getters that create copies of meshes or materials in Unity: reading them would leak memory.
        private static readonly HashSet<string> Blocked = new HashSet<string>
        {
            "material", "materials", "mesh",
        };

        private static readonly Dictionary<string, Type> TypeCache = new Dictionary<string, Type>();
        private static Dictionary<string, List<Type>> _shortNames;
        private static readonly Dictionary<string, MemberInfo> MemberCache = new Dictionary<string, MemberInfo>();

        // ------------------------------------------------------------------ types

        public static Type FindType(string name)
        {
            Type t;
            if (TypeCache.TryGetValue(name, out t))
            {
                return t;
            }
            foreach (Assembly a in AppDomain.CurrentDomain.GetAssemblies())
            {
                try
                {
                    t = a.GetType(name, false);
                }
                catch (Exception)
                {
                    t = null;
                }
                if (t != null)
                {
                    break;
                }
            }
            if (t == null && name.IndexOf('.') < 0)
            {
                List<Type> candidates;
                if (ShortNames().TryGetValue(name, out candidates))
                {
                    if (candidates.Count > 1)
                    {
                        throw new LinkError("'" + name + "' could be " + string.Join(", ", candidates.Take(6).Select(c => c.FullName).ToArray())
                                            + ". Use the full name.");
                    }
                    t = candidates[0];
                }
            }
            if (t == null)
            {
                throw new LinkError("No type called '" + name + "' is loaded.");
            }
            TypeCache[name] = t;
            return t;
        }

        private static Dictionary<string, List<Type>> ShortNames()
        {
            if (_shortNames != null)
            {
                return _shortNames;
            }
            _shortNames = new Dictionary<string, List<Type>>();
            foreach (Assembly a in AppDomain.CurrentDomain.GetAssemblies())
            {
                string an = a.GetName().Name;
                if (an != "Game" && !an.StartsWith("UnityEngine", StringComparison.Ordinal))
                {
                    continue;
                }
                Type[] types;
                try
                {
                    types = a.GetTypes();
                }
                catch (ReflectionTypeLoadException e)
                {
                    types = e.Types.Where(x => x != null).ToArray();
                }
                foreach (Type t in types)
                {
                    if (t.IsNested || t.Name.IndexOf('<') >= 0)
                    {
                        continue;
                    }
                    List<Type> list;
                    if (!_shortNames.TryGetValue(t.Name, out list))
                    {
                        list = new List<Type>();
                        _shortNames[t.Name] = list;
                    }
                    list.Add(t);
                }
            }
            return _shortNames;
        }

        // ------------------------------------------------------------------ paths

        public sealed class Target
        {
            public object Value;
            public Type StaticType; // set when the path names a type with no member (static members only)
        }

        public static Target Resolve(string path)
        {
            if (string.IsNullOrEmpty(path))
            {
                throw new LinkError("Empty path.");
            }
            bool find = false;
            string rest = path.Trim();
            if (rest.StartsWith("find:", StringComparison.Ordinal))
            {
                find = true;
                rest = rest.Substring(5);
            }
            string typeName = rest;
            string chain = "";
            int sep = rest.IndexOf("::", StringComparison.Ordinal);
            if (sep >= 0)
            {
                typeName = rest.Substring(0, sep);
                chain = rest.Substring(sep + 2);
            }
            Type type = FindType(typeName.Trim());

            object current = null;
            bool haveInstance = false;
            if (find)
            {
                if (!typeof(UnityEngine.Object).IsAssignableFrom(type))
                {
                    throw new LinkError("find: only works for Unity objects; " + type.FullName + " isn't one.");
                }
                current = UnityEngine.Object.FindFirstObjectByType(type);
                if (IsNull(current))
                {
                    throw new LinkError("No " + type.Name + " exists right now.");
                }
                haveInstance = true;
            }
            if (chain.Length == 0)
            {
                return haveInstance ? new Target { Value = current } : new Target { StaticType = type };
            }

            string walked = type.Name;
            foreach (string token in SplitChain(chain))
            {
                if (token.StartsWith("[", StringComparison.Ordinal))
                {
                    if (!haveInstance)
                    {
                        throw new LinkError("Can't index the type " + type.Name + " itself.");
                    }
                    if (IsNull(current))
                    {
                        throw new LinkError(walked + " is null.");
                    }
                    current = Index(current, token.Substring(1, token.Length - 2), walked);
                    walked += token;
                    continue;
                }
                Type lookIn = haveInstance ? (IsNull(current) ? null : current.GetType()) : type;
                if (lookIn == null)
                {
                    throw new LinkError(walked + " is null, so it has no " + token + ".");
                }
                current = GetMember(haveInstance ? current : null, lookIn, token, !haveInstance);
                haveInstance = true;
                walked += "." + token;
            }
            return new Target { Value = current };
        }

        private static List<string> SplitChain(string chain)
        {
            var tokens = new List<string>();
            var sb = new StringBuilder();
            for (int i = 0; i < chain.Length; i++)
            {
                char c = chain[i];
                if (c == '.')
                {
                    if (sb.Length > 0)
                    {
                        tokens.Add(sb.ToString());
                        sb.Length = 0;
                    }
                }
                else if (c == '[')
                {
                    if (sb.Length > 0)
                    {
                        tokens.Add(sb.ToString());
                        sb.Length = 0;
                    }
                    int end = chain.IndexOf(']', i);
                    if (end < 0)
                    {
                        throw new LinkError("Missing ']' in path.");
                    }
                    tokens.Add(chain.Substring(i, end - i + 1));
                    i = end;
                }
                else if (!char.IsWhiteSpace(c))
                {
                    sb.Append(c);
                }
            }
            if (sb.Length > 0)
            {
                tokens.Add(sb.ToString());
            }
            return tokens;
        }

        private static object Index(object obj, string key, string walked)
        {
            key = key.Trim();
            if (key.Length >= 2 && (key[0] == '"' || key[0] == '\'') && key[key.Length - 1] == key[0])
            {
                string k = key.Substring(1, key.Length - 2);
                var dict = obj as IDictionary;
                if (dict == null)
                {
                    throw new LinkError(walked + " isn't a dictionary.");
                }
                foreach (DictionaryEntry e in dict)
                {
                    if (e.Key != null && e.Key.ToString() == k)
                    {
                        return e.Value;
                    }
                }
                throw new LinkError(walked + " has no key '" + k + "'.");
            }
            int n;
            if (!int.TryParse(key, NumberStyles.Integer, CultureInfo.InvariantCulture, out n) || n < 0)
            {
                throw new LinkError("Index must be a number or a quoted key: [" + key + "].");
            }
            var list = obj as IList;
            if (list != null)
            {
                if (n >= list.Count)
                {
                    throw new LinkError(walked + " has only " + list.Count + " items.");
                }
                return list[n];
            }
            var seq = obj as IEnumerable;
            if (seq == null || obj is string)
            {
                throw new LinkError(walked + " isn't a list.");
            }
            int i = 0;
            foreach (object item in seq)
            {
                if (i++ == n)
                {
                    return item;
                }
                if (i > 100000)
                {
                    break;
                }
            }
            throw new LinkError(walked + " has only " + i + " items.");
        }

        private static object GetMember(object obj, Type type, string name, bool staticOnly)
        {
            if (Blocked.Contains(name))
            {
                throw new LinkError("'" + name + "' isn't read: reading it makes Unity create a copy.");
            }
            MemberInfo m = FindMember(type, name);
            if (m == null)
            {
                throw new LinkError(type.Name + " has no property or field called '" + name + "'.");
            }
            var p = m as PropertyInfo;
            if (p != null)
            {
                MethodInfo getter = p.GetGetMethod(true);
                if (staticOnly && !getter.IsStatic)
                {
                    throw new LinkError(type.Name + "." + name + " belongs to an instance; start from something static such as Instance.");
                }
                return Invoke(() => getter.Invoke(getter.IsStatic ? null : obj, null));
            }
            var f = (FieldInfo)m;
            if (staticOnly && !f.IsStatic)
            {
                throw new LinkError(type.Name + "." + name + " belongs to an instance; start from something static such as Instance.");
            }
            return f.GetValue(f.IsStatic ? null : obj);
        }

        private static MemberInfo FindMember(Type type, string name)
        {
            string key = type.AssemblyQualifiedName + "|" + name;
            MemberInfo cached;
            if (MemberCache.TryGetValue(key, out cached))
            {
                return cached;
            }
            MemberInfo found = null;
            for (Type t = type; t != null && found == null; t = t.BaseType)
            {
                foreach (PropertyInfo p in t.GetProperties(AllDeclared))
                {
                    if (p.Name == name && p.GetIndexParameters().Length == 0 && p.GetGetMethod(true) != null)
                    {
                        found = p;
                        break;
                    }
                }
                if (found == null)
                {
                    foreach (FieldInfo f in t.GetFields(AllDeclared))
                    {
                        if (f.Name == name)
                        {
                            found = f;
                            break;
                        }
                    }
                }
            }
            if (found == null)
            {
                // Case-insensitive fallback, so 'airspeed' finds AirSpeed.
                for (Type t = type; t != null && found == null; t = t.BaseType)
                {
                    found = t.GetProperties(AllDeclared).FirstOrDefault(p => string.Equals(p.Name, name, StringComparison.OrdinalIgnoreCase)
                                                                            && p.GetIndexParameters().Length == 0 && p.GetGetMethod(true) != null)
                            ?? (MemberInfo)t.GetFields(AllDeclared).FirstOrDefault(f => string.Equals(f.Name, name, StringComparison.OrdinalIgnoreCase));
                }
            }
            MemberCache[key] = found;
            return found;
        }

        private static object Invoke(Func<object> f)
        {
            try
            {
                return f();
            }
            catch (TargetInvocationException e)
            {
                Exception inner = e.InnerException ?? e;
                throw new LinkError("Reading it failed in the game: " + inner.GetType().Name + ": " + inner.Message);
            }
        }

        public static bool IsNull(object o)
        {
            if (o == null)
            {
                return true;
            }
            var uo = o as UnityEngine.Object;
            return !ReferenceEquals(uo, null) && uo == null; // destroyed Unity object
        }

        // ------------------------------------------------------------------ serialising values

        public static void Write(StringBuilder sb, object v, int depth, int limit)
        {
            if (IsNull(v))
            {
                sb.Append("null");
                return;
            }
            var s = v as string;
            if (s != null)
            {
                Json.WriteString(sb, s.Length > 200000 ? s.Substring(0, 200000) + "…" : s);
                return;
            }
            if (v is bool)
            {
                sb.Append((bool)v ? "true" : "false");
                return;
            }
            if (v is float)
            {
                Json.WriteNumber(sb, (float)v);
                return;
            }
            if (v is double)
            {
                Json.WriteNumber(sb, (double)v);
                return;
            }
            if (v is int || v is long || v is short || v is byte || v is uint || v is ulong || v is ushort || v is sbyte || v is decimal)
            {
                sb.Append(Convert.ToString(v, CultureInfo.InvariantCulture));
                return;
            }
            Type type = v.GetType();
            if (type.IsEnum || v is char || v is Guid || v is DateTime || v is TimeSpan)
            {
                Json.WriteString(sb, Convert.ToString(v, CultureInfo.InvariantCulture));
                return;
            }
            if (v is Type)
            {
                Json.WriteString(sb, ((Type)v).FullName);
                return;
            }
            if (WriteUnityValue(sb, v))
            {
                return;
            }
            if (type.Namespace == "System.Xml.Linq")
            {
                string xml = v.ToString();
                Json.WriteString(sb, xml.Length > 200000 ? xml.Substring(0, 200000) + "…" : xml);
                return;
            }
            if (Nullable.GetUnderlyingType(type) != null)
            {
                sb.Append("null");
                return;
            }

            var dict = v as IDictionary;
            if (dict != null)
            {
                if (depth <= 0)
                {
                    Json.WriteString(sb, "<" + FriendlyName(type) + ", " + dict.Count + " entries>");
                    return;
                }
                sb.Append('{');
                int n = 0;
                foreach (DictionaryEntry e in dict)
                {
                    if (n > 0)
                    {
                        sb.Append(',');
                    }
                    if (n++ >= limit)
                    {
                        Json.WriteString(sb, "…");
                        sb.Append(':');
                        Json.WriteString(sb, (dict.Count - limit) + " more");
                        break;
                    }
                    Json.WriteString(sb, Convert.ToString(e.Key, CultureInfo.InvariantCulture) ?? "null");
                    sb.Append(':');
                    WriteSafely(sb, () => e.Value, depth - 1, limit);
                }
                sb.Append('}');
                return;
            }

            int count;
            IEnumerable seq = AsCollection(v, out count);
            if (seq != null)
            {
                if (depth <= 0)
                {
                    Json.WriteString(sb, "<" + FriendlyName(type) + ", " + count + " items>");
                    return;
                }
                sb.Append('[');
                int n = 0;
                foreach (object item in seq)
                {
                    if (n > 0)
                    {
                        sb.Append(',');
                    }
                    if (n++ >= limit)
                    {
                        Json.WriteString(sb, "… " + (count - limit) + " more");
                        break;
                    }
                    Write(sb, item, depth - 1, limit);
                }
                sb.Append(']');
                return;
            }

            if (depth <= 0)
            {
                Json.WriteString(sb, Describe(v));
                return;
            }
            sb.Append("{\"_type\":");
            Json.WriteString(sb, FriendlyName(type));
            int written = 0;
            foreach (MemberInfo m in ReadableMembers(type, false))
            {
                if (written++ >= limit * 4)
                {
                    break;
                }
                sb.Append(',');
                Json.WriteString(sb, m.Name);
                sb.Append(':');
                MemberInfo member = m;
                WriteSafely(sb, () => ReadMember(v, member), depth - 1, limit);
            }
            sb.Append('}');
        }

        public static void WriteSafely(StringBuilder sb, Func<object> read, int depth, int limit)
        {
            object value;
            try
            {
                value = read();
            }
            catch (Exception e)
            {
                Exception inner = e is TargetInvocationException && e.InnerException != null ? e.InnerException : e;
                sb.Append("{\"_error\":");
                Json.WriteString(sb, inner.GetType().Name + ": " + inner.Message);
                sb.Append('}');
                return;
            }
            int mark = sb.Length;
            try
            {
                Write(sb, value, depth, limit);
            }
            catch (Exception e)
            {
                sb.Length = mark;
                sb.Append("{\"_error\":");
                Json.WriteString(sb, e.GetType().Name + ": " + e.Message);
                sb.Append('}');
            }
        }

        private static IEnumerable AsCollection(object v, out int count)
        {
            count = -1;
            var coll = v as ICollection;
            if (coll != null)
            {
                count = coll.Count;
                return coll;
            }
            foreach (Type i in v.GetType().GetInterfaces())
            {
                if (i.IsGenericType && i.GetGenericTypeDefinition() == typeof(IReadOnlyCollection<>))
                {
                    count = (int)i.GetProperty("Count").GetValue(v, null);
                    return (IEnumerable)v;
                }
            }
            return null;
        }

        private static bool WriteUnityValue(StringBuilder sb, object v)
        {
            if (v is Vector3)
            {
                var x = (Vector3)v;
                Vec(sb, new[] { "x", "y", "z" }, new[] { x.x, x.y, x.z });
                return true;
            }
            if (v is Vector2)
            {
                var x = (Vector2)v;
                Vec(sb, new[] { "x", "y" }, new[] { x.x, x.y });
                return true;
            }
            if (v is Vector4)
            {
                var x = (Vector4)v;
                Vec(sb, new[] { "x", "y", "z", "w" }, new[] { x.x, x.y, x.z, x.w });
                return true;
            }
            if (v is Quaternion)
            {
                Vector3 e = ((Quaternion)v).eulerAngles;
                Vec(sb, new[] { "pitch", "yaw", "roll" }, new[] { e.x, e.y, e.z });
                return true;
            }
            if (v is Color)
            {
                var c = (Color)v;
                Json.WriteString(sb, "#" + ColorUtility.ToHtmlStringRGBA(c));
                return true;
            }
            if (v is Color32)
            {
                Json.WriteString(sb, "#" + ColorUtility.ToHtmlStringRGBA((Color32)v));
                return true;
            }
            if (v is Bounds)
            {
                var b = (Bounds)v;
                sb.Append("{\"center\":");
                WriteUnityValue(sb, b.center);
                sb.Append(",\"size\":");
                WriteUnityValue(sb, b.size);
                sb.Append('}');
                return true;
            }
            return false;
        }

        private static void Vec(StringBuilder sb, string[] names, float[] values)
        {
            sb.Append('{');
            for (int i = 0; i < names.Length; i++)
            {
                if (i > 0)
                {
                    sb.Append(',');
                }
                Json.WriteString(sb, names[i]);
                sb.Append(':');
                Json.WriteNumber(sb, values[i]);
            }
            sb.Append('}');
        }

        public static string Describe(object v)
        {
            if (IsNull(v))
            {
                return "null";
            }
            var uo = v as UnityEngine.Object;
            if (uo != null)
            {
                return "<" + FriendlyName(v.GetType()) + " '" + uo.name + "'>";
            }
            return "<" + FriendlyName(v.GetType()) + ">";
        }

        public static string FriendlyName(Type t)
        {
            if (t == null)
            {
                return "?";
            }
            if (t.IsArray)
            {
                return FriendlyName(t.GetElementType()) + "[]";
            }
            if (!t.IsGenericType)
            {
                return t.Name;
            }
            string n = t.Name;
            int tick = n.IndexOf('`');
            if (tick >= 0)
            {
                n = n.Substring(0, tick);
            }
            return n + "<" + string.Join(",", t.GetGenericArguments().Select(FriendlyName).ToArray()) + ">";
        }

        // ------------------------------------------------------------------ members

        private static bool StopAt(Type t)
        {
            return t == null || t == typeof(object) || t == typeof(UnityEngine.Object) || t == typeof(Component)
                   || t == typeof(Behaviour) || t == typeof(MonoBehaviour) || t == typeof(ScriptableObject) || t == typeof(ValueType);
        }

        private static bool IsGameType(Type t)
        {
            return t.Assembly.GetName().Name == "Game";
        }

        // Members shown when expanding an object: public ones, plus non-public properties of the
        // game's own types (the game keeps values such as Heading and IAS in private properties).
        public static List<MemberInfo> ReadableMembers(Type type, bool everything)
        {
            var result = new List<MemberInfo>();
            var seen = new HashSet<string>();
            for (Type t = type; !StopAt(t); t = t.BaseType)
            {
                bool game = IsGameType(t);
                foreach (PropertyInfo p in t.GetProperties(AllDeclared))
                {
                    MethodInfo g = p.GetGetMethod(true);
                    if (g == null || (g.IsStatic && !everything) || p.GetIndexParameters().Length > 0
                        || p.Name.IndexOf('.') >= 0 || Blocked.Contains(p.Name) || !seen.Add(p.Name))
                    {
                        continue;
                    }
                    if (everything || g.IsPublic || game)
                    {
                        result.Add(p);
                    }
                }
                foreach (FieldInfo f in t.GetFields(AllDeclared))
                {
                    if (f.Name.IndexOf('<') >= 0 || (f.IsStatic && !everything) || !seen.Add(f.Name))
                    {
                        continue;
                    }
                    if (everything || f.IsPublic)
                    {
                        result.Add(f);
                    }
                }
            }
            return result;
        }

        public static object ReadMember(object obj, MemberInfo m)
        {
            var p = m as PropertyInfo;
            if (p != null)
            {
                MethodInfo g = p.GetGetMethod(true);
                return g.Invoke(g.IsStatic ? null : obj, null);
            }
            var f = (FieldInfo)m;
            return f.GetValue(f.IsStatic ? null : obj);
        }

        public static string MemberType(MemberInfo m)
        {
            var p = m as PropertyInfo;
            return FriendlyName(p != null ? p.PropertyType : ((FieldInfo)m).FieldType);
        }

        public static bool MemberIsStatic(MemberInfo m)
        {
            var p = m as PropertyInfo;
            return p != null ? p.GetGetMethod(true).IsStatic : ((FieldInfo)m).IsStatic;
        }

        public static bool MemberIsPublic(MemberInfo m)
        {
            var p = m as PropertyInfo;
            return p != null ? p.GetGetMethod(true).IsPublic : ((FieldInfo)m).IsPublic;
        }

        public static IEnumerable<MethodInfo> Methods(Type type)
        {
            var seen = new HashSet<string>();
            for (Type t = type; !StopAt(t); t = t.BaseType)
            {
                foreach (MethodInfo m in t.GetMethods(AllDeclared))
                {
                    if (m.IsSpecialName || m.Name.IndexOf('<') >= 0 || m.Name.IndexOf('.') >= 0)
                    {
                        continue;
                    }
                    string sig = m.Name + "(" + string.Join(", ", m.GetParameters().Select(x => FriendlyName(x.ParameterType) + " " + x.Name).ToArray()) + ")";
                    if (seen.Add(sig))
                    {
                        yield return m;
                    }
                }
            }
        }
    }
}

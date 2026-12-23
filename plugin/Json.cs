// Minimal JSON reading and writing for SP2Link (Unity's Mono has no general JSON library).

using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;

namespace SP2Link
{
    internal sealed class LinkError : Exception
    {
        public LinkError(string message) : base(message) { }
    }

    internal static class Json
    {
        public static string Quote(string s)
        {
            if (s == null)
            {
                return "null";
            }
            var sb = new StringBuilder(s.Length + 2);
            WriteString(sb, s);
            return sb.ToString();
        }

        public static void WriteString(StringBuilder sb, string s)
        {
            if (s == null)
            {
                sb.Append("null");
                return;
            }
            sb.Append('"');
            foreach (char c in s)
            {
                switch (c)
                {
                    case '"': sb.Append("\\\""); break;
                    case '\\': sb.Append("\\\\"); break;
                    case '\n': sb.Append("\\n"); break;
                    case '\r': sb.Append("\\r"); break;
                    case '\t': sb.Append("\\t"); break;
                    default:
                        if (c < 0x20)
                        {
                            sb.Append("\\u").Append(((int)c).ToString("x4"));
                        }
                        else
                        {
                            sb.Append(c);
                        }
                        break;
                }
            }
            sb.Append('"');
        }

        public static void WriteNumber(StringBuilder sb, double d)
        {
            if (double.IsNaN(d) || double.IsInfinity(d))
            {
                WriteString(sb, d.ToString(CultureInfo.InvariantCulture));
            }
            else
            {
                sb.Append(d.ToString("R", CultureInfo.InvariantCulture));
            }
        }

        public static void WriteNumber(StringBuilder sb, float f)
        {
            if (float.IsNaN(f) || float.IsInfinity(f))
            {
                WriteString(sb, f.ToString(CultureInfo.InvariantCulture));
            }
            else
            {
                sb.Append(f.ToString("R", CultureInfo.InvariantCulture));
            }
        }

        public static string Error(string message)
        {
            return "{\"error\":" + Quote(message) + "}";
        }

        // ------------------------------------------------------------------ parsing

        public static Dictionary<string, object> ParseObject(string text)
        {
            if (string.IsNullOrEmpty(text) || text.Trim().Length == 0)
            {
                return new Dictionary<string, object>();
            }
            int i = 0;
            object value = ParseValue(text, ref i, 0);
            SkipWhitespace(text, ref i);
            if (i != text.Length)
            {
                throw new LinkError("Unexpected text after the JSON body.");
            }
            var obj = value as Dictionary<string, object>;
            if (obj == null)
            {
                throw new LinkError("The request body must be a JSON object.");
            }
            return obj;
        }

        private static void SkipWhitespace(string s, ref int i)
        {
            while (i < s.Length && char.IsWhiteSpace(s[i]))
            {
                i++;
            }
        }

        private static object ParseValue(string s, ref int i, int nesting)
        {
            if (nesting > 32)
            {
                throw new LinkError("JSON nested too deeply.");
            }
            SkipWhitespace(s, ref i);
            if (i >= s.Length)
            {
                throw new LinkError("JSON ended early.");
            }
            char c = s[i];
            if (c == '{')
            {
                i++;
                var obj = new Dictionary<string, object>();
                SkipWhitespace(s, ref i);
                if (i < s.Length && s[i] == '}')
                {
                    i++;
                    return obj;
                }
                while (true)
                {
                    SkipWhitespace(s, ref i);
                    if (i >= s.Length || s[i] != '"')
                    {
                        throw new LinkError("Expected a quoted key in JSON.");
                    }
                    string key = ParseString(s, ref i);
                    SkipWhitespace(s, ref i);
                    if (i >= s.Length || s[i] != ':')
                    {
                        throw new LinkError("Expected ':' in JSON.");
                    }
                    i++;
                    obj[key] = ParseValue(s, ref i, nesting + 1);
                    SkipWhitespace(s, ref i);
                    if (i < s.Length && s[i] == ',')
                    {
                        i++;
                        continue;
                    }
                    if (i < s.Length && s[i] == '}')
                    {
                        i++;
                        return obj;
                    }
                    throw new LinkError("Expected ',' or '}' in JSON.");
                }
            }
            if (c == '[')
            {
                i++;
                var list = new List<object>();
                SkipWhitespace(s, ref i);
                if (i < s.Length && s[i] == ']')
                {
                    i++;
                    return list;
                }
                while (true)
                {
                    list.Add(ParseValue(s, ref i, nesting + 1));
                    SkipWhitespace(s, ref i);
                    if (i < s.Length && s[i] == ',')
                    {
                        i++;
                        continue;
                    }
                    if (i < s.Length && s[i] == ']')
                    {
                        i++;
                        return list;
                    }
                    throw new LinkError("Expected ',' or ']' in JSON.");
                }
            }
            if (c == '"')
            {
                return ParseString(s, ref i);
            }
            if (Matches(s, i, "true"))
            {
                i += 4;
                return true;
            }
            if (Matches(s, i, "false"))
            {
                i += 5;
                return false;
            }
            if (Matches(s, i, "null"))
            {
                i += 4;
                return null;
            }
            int start = i;
            while (i < s.Length && "+-0123456789.eE".IndexOf(s[i]) >= 0)
            {
                i++;
            }
            double d;
            if (i == start || !double.TryParse(s.Substring(start, i - start), NumberStyles.Float, CultureInfo.InvariantCulture, out d))
            {
                throw new LinkError("Invalid JSON value.");
            }
            return d;
        }

        private static bool Matches(string s, int i, string word)
        {
            return string.CompareOrdinal(s, i, word, 0, word.Length) == 0;
        }

        private static string ParseString(string s, ref int i)
        {
            i++; // opening quote
            var sb = new StringBuilder();
            while (i < s.Length)
            {
                char c = s[i++];
                if (c == '"')
                {
                    return sb.ToString();
                }
                if (c != '\\')
                {
                    sb.Append(c);
                    continue;
                }
                if (i >= s.Length)
                {
                    break;
                }
                char e = s[i++];
                switch (e)
                {
                    case '"': sb.Append('"'); break;
                    case '\\': sb.Append('\\'); break;
                    case '/': sb.Append('/'); break;
                    case 'b': sb.Append('\b'); break;
                    case 'f': sb.Append('\f'); break;
                    case 'n': sb.Append('\n'); break;
                    case 'r': sb.Append('\r'); break;
                    case 't': sb.Append('\t'); break;
                    case 'u':
                        if (i + 4 > s.Length)
                        {
                            throw new LinkError("Bad \\u escape in JSON.");
                        }
                        sb.Append((char)int.Parse(s.Substring(i, 4), NumberStyles.HexNumber, CultureInfo.InvariantCulture));
                        i += 4;
                        break;
                    default:
                        throw new LinkError("Bad escape in JSON.");
                }
            }
            throw new LinkError("Unterminated string in JSON.");
        }

        // ------------------------------------------------------------------ request helpers

        public static string GetString(Dictionary<string, object> body, string key, string fallback)
        {
            object v;
            if (!body.TryGetValue(key, out v) || v == null)
            {
                return fallback;
            }
            var s = v as string;
            if (s == null)
            {
                throw new LinkError("'" + key + "' must be a string.");
            }
            return s;
        }

        public static int GetInt(Dictionary<string, object> body, string key, int fallback, int min, int max)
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
            return Math.Max(min, Math.Min(max, (int)(double)v));
        }

        public static bool GetBool(Dictionary<string, object> body, string key, bool fallback)
        {
            object v;
            if (!body.TryGetValue(key, out v) || v == null)
            {
                return fallback;
            }
            if (!(v is bool))
            {
                throw new LinkError("'" + key + "' must be true or false.");
            }
            return (bool)v;
        }

        public static List<string> GetStrings(Dictionary<string, object> body, string key)
        {
            object v;
            var result = new List<string>();
            if (!body.TryGetValue(key, out v) || v == null)
            {
                return result;
            }
            var list = v as List<object>;
            if (list == null)
            {
                throw new LinkError("'" + key + "' must be a list of strings.");
            }
            foreach (object item in list)
            {
                var s = item as string;
                if (s == null)
                {
                    throw new LinkError("'" + key + "' must be a list of strings.");
                }
                result.Add(s);
            }
            return result;
        }
    }
}

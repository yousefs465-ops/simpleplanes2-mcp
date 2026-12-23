// Tests SP2Link's server, JSON and reading code without the game: a fake "game" made of plain
// objects stands in, and the plugin's own request handlers answer.

using System.Net;
using System.Net.Http.Headers;
using System.Reflection;
using System.Text;
using System.Text.Json;
using SP2Link;

namespace FakeGame
{
    public class FakeControls
    {
        public float Throttle = 0.75f;
        public bool LandingGearDown => true;
    }

    public class FakeAircraft
    {
        public float AirSpeed => 42.5f;
        private float Heading => 270f;
        public List<int> Parts = new() { 1, 2, 3 };
        public Dictionary<string, float> Map = new() { { "a", 1.5f } };
        public FakeControls Controls { get; } = new();
        public float Broken => throw new InvalidOperationException("boom");
        public double NaNValue => double.NaN;
        public string Text => "he said \"hi\"\n";
        public UnityEngine.Vector3 Position => new UnityEngine.Vector3(1f, 2f, 3f);
        public FakeAircraft Self => this; // a loop, to check depth limits
    }

    public class FakeFlight
    {
        public static FakeFlight Instance { get; } = new();
        public FakeAircraft Aircraft { get; } = new();
        public static FakeFlight Missing => null;
    }
}

namespace Harness
{
    public static class Program
    {
        private static int _failures;

        private static void Check(bool ok, string what)
        {
            Console.WriteLine((ok ? "  ok    " : "  FAIL  ") + what);
            if (!ok)
            {
                _failures++;
            }
        }

        private static readonly Type PluginType = typeof(SP2LinkPlugin);

        private static string Call(string handler, Dictionary<string, object> body)
        {
            MethodInfo m = PluginType.GetMethod(handler, BindingFlags.NonPublic | BindingFlags.Static)!;
            try
            {
                return (string)m.Invoke(null, new object[] { body })!;
            }
            catch (TargetInvocationException e) when (e.InnerException is LinkError le)
            {
                throw le;
            }
        }

        // A tiny valid JPEG, standing in for a screenshot.
        private const string TinyJpeg = "/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP//////////////////////////////////////////////////////////////////////////////////////wgALCAABAAEBAREA/8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQABPxA=";

        private static Action<Job> Runner(Func<bool> stalled) => job =>
        {
            if (stalled())
            {
                return; // simulate a paused game: the job never runs
            }
            Task.Run(() =>
            {
                try
                {
                    job.Result = job.Route switch
                    {
                        "read" => Call("HandleRead", job.Body),
                        "inspect" => Call("HandleInspect", job.Body),
                        "craft-xml" => Call("HandleCraftXml", job.Body),
                        "part-info" => Builder.PartInfo(job.Body),
                        "designer/add-part" => Builder.AddPart(job.Body),
                        "designer/attach" => Builder.Attach(job.Body, true),
                        "designer/connect" => Builder.Attach(job.Body, false),
                        "designer/move" => Builder.Move(job.Body),
                        "designer/delete" => Builder.Delete(job.Body),
                        "designer/select" => Builder.Select(job.Body),
                        "designer/load-xml" => Builder.LoadXml(job.Body),
                        "designer/undo" => Builder.Undo(job.Body),
                        "screenshot" => "{\"width\":1,\"height\":1,\"screenWidth\":2560,\"screenHeight\":1600,\"format\":\"jpeg\",\"data\":\"" + TinyJpeg + "\"}",
                        _ => Json.Error("not in harness"),
                    };
                }
                catch (LinkError e)
                {
                    job.Status = 400;
                    job.Result = Json.Error(e.Message);
                }
                catch (Exception e)
                {
                    job.Status = 500;
                    job.Result = Json.Error(e.ToString());
                }
                finally
                {
                    job.Done.Set();
                }
            });
        };

        // harness --serve <game dir> <designer craft xml>: act as the game for the server's tests until stdin closes.
        private static int Serve(string gameDir, string designerXml)
        {
            Assets.Scripts.Craft.AircraftData.XmlFile = designerXml;
            Assets.Scripts.GameState.Instance = new Assets.Scripts.GameState();
            var plane = new Assets.Scripts.Craft.AircraftScript();
            Assets.Scripts.Flight.FlightSceneScript.Instance = new Assets.Scripts.Flight.FlightSceneScript
            {
                LocalPlayer = new Assets.Scripts.Flight.FlightScenePlayer { Aircraft = plane },
            };
            Assets.Scripts.Design.Designer.Instance = new Assets.Scripts.Design.Designer
            {
                Aircraft = new Assets.Scripts.Craft.AircraftScript(),
                SelectedPart = new Assets.Scripts.Craft.Parts.PartScript { Part = new Assets.Scripts.Craft.Parts.PartData { Id = 2 } },
            };
            const string status = "{\"secondsSinceLastFrame\":0.01,\"state\":{\"plugin\":\"0.2.0\",\"gameVersion\":\"0.1.100\","
                                  + "\"unity\":\"6000.3.20f1\",\"activeScene\":\"Terrain\",\"loadedScenes\":[\"Terrain\"],\"focused\":true,"
                                  + "\"runInBackground\":true,\"frame\":123,\"timeScale\":1,\"flightScene\":true,\"designer\":false,"
                                  + "\"gameState\":{\"IsPaused\":false,\"IsInDesigner\":false,\"IsInLevel\":true,\"CurrentLevelName\":null,"
                                  + "\"CurrentMapName\":\"Wright Isles\"}}}";
            var server = new LinkServer(Path.Combine(gameDir, "BepInEx", "SP2Link", "connection.json"), Runner(() => false), () => status);
            server.Start("0.2.0");
            Console.WriteLine("serving on " + server.Port);
            Console.In.ReadToEnd();
            server.Stop();
            return 0;
        }

        public static async Task<int> Main(string[] args)
        {
            if (args.Length == 3 && args[0] == "--serve")
            {
                return Serve(args[1], args[2]);
            }
            string dir = Path.Combine(Path.GetTempPath(), "sp2link-harness-" + Guid.NewGuid().ToString("N"));
            string file = Path.Combine(dir, "SP2Link", "connection.json");
            bool stall = false;

            var server = new LinkServer(file, Runner(() => stall), () => "{\"secondsSinceLastFrame\":0,\"state\":{\"plugin\":\"test\"}}");
            server.Start("test");

            Console.WriteLine("json");
            Check(Json.Quote(null) == "null", "a missing string becomes null, not a crash (scene name at startup)");
            var nb = new StringBuilder();
            Json.WriteString(nb, null);
            Check(nb.ToString() == "null", "same when writing");

            Console.WriteLine("connection file");
            Check(File.Exists(file), "written");
            var conn = JsonDocument.Parse(File.ReadAllText(file)).RootElement;
            Check(conn.GetProperty("port").GetInt32() == server.Port, "has the port");
            string token = conn.GetProperty("token").GetString()!;
            Check(token.Length == 64, "has a 64-character token");
            Check((File.GetUnixFileMode(file) & (UnixFileMode)0b111111) == 0, "only the owner can read it (mode 600)");

            var url = "http://127.0.0.1:" + server.Port;
            using var http = new HttpClient(new HttpClientHandler { UseProxy = false });

            Console.WriteLine("security");
            var r = await http.GetAsync(url + "/status");
            Check(r.StatusCode == HttpStatusCode.Unauthorized, "no token → 401");
            var req = new HttpRequestMessage(HttpMethod.Get, url + "/status");
            req.Headers.Authorization = new AuthenticationHeaderValue("Bearer", token.Substring(0, 63) + (token[63] == '0' ? "1" : "0"));
            Check((await http.SendAsync(req)).StatusCode == HttpStatusCode.Unauthorized, "wrong token → 401");
            req = new HttpRequestMessage(HttpMethod.Get, url + "/status");
            req.Headers.Authorization = new AuthenticationHeaderValue("Bearer", token);
            req.Headers.Add("Origin", "https://evil.example");
            Check((await http.SendAsync(req)).StatusCode == HttpStatusCode.Forbidden, "request from a web page → 403");

            http.DefaultRequestHeaders.Authorization = new AuthenticationHeaderValue("Bearer", token);
            r = await http.GetAsync(url + "/status");
            Check(r.StatusCode == HttpStatusCode.OK && (await r.Content.ReadAsStringAsync()).Contains("\"plugin\":\"test\""), "status with token → 200");
            Check((await http.PostAsync(url + "/nope", new StringContent("{}"))).StatusCode == HttpStatusCode.NotFound, "unknown route → 404");
            r = await http.PostAsync(url + "/read", new StringContent("{\"paths\": [", Encoding.UTF8, "application/json"));
            Check(r.StatusCode == HttpStatusCode.BadRequest, "broken JSON → 400");

            async Task<JsonElement> Post(string route, string json, HttpStatusCode expect = HttpStatusCode.OK)
            {
                var resp = await http.PostAsync(url + "/" + route, new StringContent(json, Encoding.UTF8, "application/json"));
                string text = await resp.Content.ReadAsStringAsync();
                if (resp.StatusCode != expect)
                {
                    Console.WriteLine("    got " + (int)resp.StatusCode + ": " + text);
                }
                Check(resp.StatusCode == expect, route + " → " + (int)expect);
                return JsonDocument.Parse(text).RootElement;
            }

            const string A = "FakeGame.FakeFlight::Instance.Aircraft";
            Console.WriteLine("read");
            var values = (await Post("read", JsonSerializer.Serialize(new
            {
                paths = new[]
                {
                    A + ".AirSpeed", A + ".Heading", A + ".Parts[1]", A + ".Map[\"a\"]", A + ".Controls.Throttle",
                    A + ".Controls.LandingGearDown", A + ".Broken", A + ".Nope", "FakeGame.FakeFlight", A + ".NaNValue",
                    A + ".Text", A + ".Position", A + ".airspeed", "FakeGame.FakeFlight::Missing.Aircraft", "No.Such.Type::X",
                    A + ".Parts[9]", A + ".Parts",
                },
            }))).GetProperty("values");
            JsonElement V(int i) => values[i].TryGetProperty("value", out var v) ? v : default;
            string E(int i) => values[i].TryGetProperty("error", out var e) ? e.GetString()! : "";
            Check(V(0).GetDouble() == 42.5, "public property");
            Check(V(1).GetDouble() == 270, "private property (like the game's Heading)");
            Check(V(2).GetInt32() == 2, "list index");
            Check(V(3).GetDouble() == 1.5, "dictionary key");
            Check(V(4).GetDouble() == 0.75, "field on a child object");
            Check(V(5).GetBoolean(), "bool");
            Check(E(6).Contains("boom"), "a getter that throws gives an error, not a crash");
            Check(E(7).Contains("no property or field called 'Nope'"), "unknown member is explained");
            Check(E(8).Contains("add ::Member"), "a bare type name is explained");
            Check(V(9).GetString() == "NaN", "NaN becomes a string");
            Check(V(10).GetString() == "he said \"hi\"\n", "quotes and newlines survive");
            Check(V(11).GetProperty("z").GetDouble() == 3, "Vector3 → {x,y,z}");
            Check(V(12).GetDouble() == 42.5, "names are case-insensitive");
            Check(E(13).Contains("is null"), "walking through null is explained");
            Check(E(14).Contains("No type called"), "unknown type is explained");
            Check(E(15).Contains("only 3 items"), "index past the end is explained");
            Check(V(16).GetString()!.Contains("3 items"), "a list at depth 0 is summarised");

            var deep = (await Post("read", "{\"paths\": [\"" + A + "\"], \"depth\": 3}")).GetProperty("values")[0].GetProperty("value");
            Check(deep.GetProperty("AirSpeed").GetDouble() == 42.5, "depth 3 expands the object");
            Check(!deep.TryGetProperty("Heading", out _), "expansion leaves out private members of non-game types (Game.dll's are kept)");
            Check(deep.GetProperty("Broken").GetProperty("_error").GetString()!.Contains("boom"), "a throwing getter inside an expansion is contained");
            Check(deep.GetProperty("Parts").GetArrayLength() == 3, "lists expand");
            Check(deep.GetProperty("Self").GetProperty("Self").GetProperty("Self").ValueKind == JsonValueKind.String, "loops stop at the depth limit");

            Console.WriteLine("inspect");
            var ins = await Post("inspect", "{\"path\": \"" + A + "\", \"methods\": true}");
            var members = ins.GetProperty("members").EnumerateArray().ToDictionary(m => m.GetProperty("name").GetString()!);
            Check(ins.GetProperty("type").GetString() == "FakeGame.FakeAircraft", "type name");
            Check(members.ContainsKey("Heading") && members["Heading"].GetProperty("public").GetBoolean() == false, "lists private members, marked");
            Check(members["AirSpeed"].GetProperty("value").GetDouble() == 42.5, "shows current values");
            Check(members["Broken"].GetProperty("value").GetProperty("_error").GetString()!.Contains("boom"), "contains a throwing getter");
            Check(ins.GetProperty("methods").EnumerateArray().Any(m => m.GetString()!.Contains("ToString")) == false, "methods list stops at object");
            var stat = await Post("inspect", "{\"path\": \"FakeGame.FakeFlight\"}");
            Check(stat.GetProperty("members").EnumerateArray().Any(m => m.GetProperty("name").GetString() == "Instance"), "a type lists its static members");
            await Post("inspect", "{\"path\": \"Nope.Nope\"}", HttpStatusCode.BadRequest);

            Console.WriteLine("multiplayer rule");
            Check(!Builder.IsMultiplayer(0, 0, false, false), "standalone designer (no session) → allowed");
            Check(!Builder.IsMultiplayer(0, 1, true, false), "single player (local host) → allowed");
            Check(Builder.IsMultiplayer(1, 2, true, false), "hosting with another player → refused");
            Check(Builder.IsMultiplayer(0, 1, false, false), "guest in someone else's game → refused");
            Check(Builder.IsMultiplayer(0, 0, false, true), "connecting to someone else's game → refused");

            Console.WriteLine("designer changes");
            Assets.Scripts.Design.Designer.Instance = null;
            var noDesigner = await Post("designer/add-part", "{\"part\": \"Fuselage\"}", HttpStatusCode.BadRequest);
            Check(noDesigner.GetProperty("error").GetString()!.Contains("designer isn't open"), "refused when the designer isn't open");
            Builder.AllowChanges = false;
            var off = await Post("designer/delete", "{\"part\": 1}", HttpStatusCode.BadRequest);
            Check(off.GetProperty("error").GetString()!.Contains("turned off"), "refused when changes are turned off in the config");
            Builder.AllowChanges = true;
            Assets.Scripts.Design.Designer.Instance = new Assets.Scripts.Design.Designer { Aircraft = new Assets.Scripts.Craft.AircraftScript() };
            var missing = await Post("designer/add-part", "{\"part\": \"Fuselage\"}", HttpStatusCode.BadRequest);
            Check(missing.GetProperty("error").GetString()!.Contains("This game version has no"), "a game without the expected code gets an explanation, not a crash");
            Assets.Scripts.Design.Designer.Instance = null;

            Console.WriteLine("game not answering");
            stall = true;
            var t0 = DateTime.UtcNow;
            var slow = await Post("read", "{\"paths\": [\"" + A + ".AirSpeed\"]}", HttpStatusCode.ServiceUnavailable);
            Check(slow.GetProperty("error").GetString()!.Contains("didn't answer"), "explains the timeout");
            Check((DateTime.UtcNow - t0).TotalSeconds < 7, "gives up after about 5 seconds");
            stall = false;
            await Post("read", "{\"paths\": [\"" + A + ".AirSpeed\"]}");

            Console.WriteLine("shutdown");
            server.Stop();
            Check(!File.Exists(file), "connection file removed");
            bool refused;
            try
            {
                await http.GetAsync(url + "/status");
                refused = false;
            }
            catch (HttpRequestException)
            {
                refused = true;
            }
            Check(refused, "port closed");
            Directory.Delete(dir, true);

            Console.WriteLine(_failures == 0 ? "ALL HARNESS CHECKS PASSED" : _failures + " CHECK(S) FAILED");
            return _failures == 0 ? 0 : 1;
        }
    }
}

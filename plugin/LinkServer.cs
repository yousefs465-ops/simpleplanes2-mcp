// A tiny HTTP server for SP2Link. It listens on 127.0.0.1 only, on a random port, and answers only
// requests that carry the secret token from connection.json (on macOS, a file only this user can read).
// Requests from web pages are refused. Work that touches the game is handed to Unity's main thread.

using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;

namespace SP2Link
{
    internal sealed class Job
    {
        public string Route;
        public Dictionary<string, object> Body;
        public bool EndOfFrame;
        public string Result;
        public int Status = 200;
        public volatile bool Abandoned;
        public readonly ManualResetEvent Done = new ManualResetEvent(false);
    }

    internal sealed class LinkServer
    {
        private const int MaxHeaderBytes = 16 * 1024;
        private const int MaxBodyBytes = 8 * 1024 * 1024; // whole crafts for load-xml

        private readonly Action<Job> _enqueue;
        private readonly Func<string> _status;
        private readonly string _connectionFile;
        private TcpListener _listener;
        private Thread _thread;
        private volatile bool _running;
        private string _token;

        public int Port { get; private set; }

        public LinkServer(string connectionFile, Action<Job> enqueue, Func<string> status)
        {
            _connectionFile = connectionFile;
            _enqueue = enqueue;
            _status = status;
        }

        public void Start(string pluginVersion)
        {
            var bytes = new byte[32];
            using (var rng = new RNGCryptoServiceProvider())
            {
                rng.GetBytes(bytes);
            }
            _token = BitConverter.ToString(bytes).Replace("-", "").ToLowerInvariant();

            _listener = new TcpListener(IPAddress.Loopback, 0);
            _listener.Start();
            Port = ((IPEndPoint)_listener.LocalEndpoint).Port;
            WriteConnectionFile(pluginVersion);

            _running = true;
            _thread = new Thread(Loop) { IsBackground = true, Name = "SP2Link server" };
            _thread.Start();
        }

        public void Stop()
        {
            _running = false;
            try
            {
                _listener?.Stop();
            }
            catch (Exception)
            {
                // Already stopped.
            }
            try
            {
                if (File.Exists(_connectionFile))
                {
                    File.Delete(_connectionFile);
                }
            }
            catch (Exception)
            {
                // Nothing useful to do while shutting down.
            }
        }

        [DllImport("libc", EntryPoint = "chmod", SetLastError = true)]
        private static extern int ChmodUnix(string path, int mode);

        // macOS only. Windows (and Wine) has no libc; there the file keeps the folder's own permissions.
        private static void Chmod(string path, int mode)
        {
            if (Path.DirectorySeparatorChar == '/')
            {
                ChmodUnix(path, mode);
            }
        }

        private void WriteConnectionFile(string pluginVersion)
        {
            string dir = Path.GetDirectoryName(_connectionFile);
            Directory.CreateDirectory(dir);
            Chmod(dir, Convert.ToInt32("700", 8));
            string json = "{\"port\":" + Port.ToString(CultureInfo.InvariantCulture)
                          + ",\"token\":" + Json.Quote(_token)
                          + ",\"pid\":" + System.Diagnostics.Process.GetCurrentProcess().Id.ToString(CultureInfo.InvariantCulture)
                          + ",\"plugin\":" + Json.Quote(pluginVersion)
                          + ",\"started\":" + Json.Quote(DateTime.UtcNow.ToString("o", CultureInfo.InvariantCulture)) + "}\n";
            string tmp = _connectionFile + ".tmp";
            File.WriteAllText(tmp, json, new UTF8Encoding(false));
            Chmod(tmp, Convert.ToInt32("600", 8));
            if (File.Exists(_connectionFile))
            {
                File.Delete(_connectionFile);
            }
            File.Move(tmp, _connectionFile);
        }

        private void Loop()
        {
            while (_running)
            {
                TcpClient client;
                try
                {
                    client = _listener.AcceptTcpClient();
                }
                catch (Exception)
                {
                    if (!_running)
                    {
                        return;
                    }
                    Thread.Sleep(100);
                    continue;
                }
                try
                {
                    Handle(client);
                }
                catch (Exception)
                {
                    // A broken connection only affects that request.
                }
                finally
                {
                    try
                    {
                        client.Close();
                    }
                    catch (Exception)
                    {
                        // Ignore.
                    }
                }
            }
        }

        private void Handle(TcpClient client)
        {
            client.ReceiveTimeout = 5000;
            client.SendTimeout = 15000;
            NetworkStream stream = client.GetStream();

            // Read the request line and headers.
            var head = new MemoryStream();
            int matched = 0;
            while (matched < 4)
            {
                int b = stream.ReadByte();
                if (b < 0)
                {
                    return;
                }
                head.WriteByte((byte)b);
                if (head.Length > MaxHeaderBytes)
                {
                    Respond(stream, 431, Json.Error("Headers too large."));
                    return;
                }
                matched = (b == "\r\n\r\n"[matched]) ? matched + 1 : (b == '\r' ? 1 : 0);
            }
            string[] lines = Encoding.ASCII.GetString(head.ToArray()).Split(new[] { "\r\n" }, StringSplitOptions.None);
            string[] requestLine = lines[0].Split(' ');
            if (requestLine.Length < 2)
            {
                Respond(stream, 400, Json.Error("Bad request."));
                return;
            }
            string method = requestLine[0];
            string path = requestLine[1];
            var headers = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            for (int i = 1; i < lines.Length; i++)
            {
                int colon = lines[i].IndexOf(':');
                if (colon > 0)
                {
                    headers[lines[i].Substring(0, colon).Trim()] = lines[i].Substring(colon + 1).Trim();
                }
            }

            // Web pages always send Origin; the MCP server never does.
            if (headers.ContainsKey("Origin"))
            {
                Respond(stream, 403, Json.Error("Requests from web pages are not accepted."));
                return;
            }
            string auth;
            headers.TryGetValue("Authorization", out auth);
            if (auth == null || !SameText(auth, "Bearer " + _token))
            {
                Respond(stream, 401, Json.Error("Missing or wrong token."));
                return;
            }

            string bodyText = "";
            string lengthText;
            if (headers.TryGetValue("Content-Length", out lengthText))
            {
                int length;
                if (!int.TryParse(lengthText, NumberStyles.Integer, CultureInfo.InvariantCulture, out length) || length < 0 || length > MaxBodyBytes)
                {
                    Respond(stream, 413, Json.Error("Body too large."));
                    return;
                }
                var body = new byte[length];
                int read = 0;
                while (read < length)
                {
                    int n = stream.Read(body, read, length - read);
                    if (n <= 0)
                    {
                        return;
                    }
                    read += n;
                }
                bodyText = Encoding.UTF8.GetString(body);
            }

            if (method == "GET" && path == "/status")
            {
                Respond(stream, 200, _status());
                return;
            }
            if (method != "POST")
            {
                Respond(stream, 404, Json.Error("Unknown request."));
                return;
            }

            string route;
            int timeoutMs = 5000;
            bool endOfFrame = false;
            switch (path)
            {
                case "/read":
                case "/inspect":
                case "/craft-xml":
                case "/part-info":
                case "/designer/add-part":
                case "/designer/attach":
                case "/designer/connect":
                case "/designer/move":
                case "/designer/delete":
                case "/designer/select":
                case "/designer/load-xml":
                case "/designer/undo":
                    route = path.Substring(1);
                    break;
                case "/screenshot":
                    route = "screenshot";
                    endOfFrame = true;
                    timeoutMs = 10000;
                    break;
                default:
                    Respond(stream, 404, Json.Error("Unknown request."));
                    return;
            }

            Dictionary<string, object> parsed;
            try
            {
                parsed = Json.ParseObject(bodyText);
            }
            catch (LinkError e)
            {
                Respond(stream, 400, Json.Error(e.Message));
                return;
            }

            var job = new Job { Route = route, Body = parsed, EndOfFrame = endOfFrame };
            _enqueue(job);
            if (!job.Done.WaitOne(timeoutMs))
            {
                job.Abandoned = true;
                Respond(stream, 503, Json.Error("The game didn't answer within " + (timeoutMs / 1000)
                                                + " seconds. It may be loading, or paused because its window isn't in front."));
                return;
            }
            Respond(stream, job.Status, job.Result);
        }

        private static bool SameText(string a, string b)
        {
            if (a.Length != b.Length)
            {
                return false;
            }
            int diff = 0;
            for (int i = 0; i < a.Length; i++)
            {
                diff |= a[i] ^ b[i];
            }
            return diff == 0;
        }

        private static void Respond(NetworkStream stream, int status, string json)
        {
            byte[] body = Encoding.UTF8.GetBytes(json ?? "{}");
            string reason = status == 200 ? "OK" : "Error";
            string head = "HTTP/1.1 " + status.ToString(CultureInfo.InvariantCulture) + " " + reason + "\r\n"
                          + "Content-Type: application/json; charset=utf-8\r\n"
                          + "Content-Length: " + body.Length.ToString(CultureInfo.InvariantCulture) + "\r\n"
                          + "Cache-Control: no-store\r\n"
                          + "Connection: close\r\n\r\n";
            byte[] headBytes = Encoding.ASCII.GetBytes(head);
            stream.Write(headBytes, 0, headBytes.Length);
            stream.Write(body, 0, body.Length);
            stream.Flush();
        }
    }
}

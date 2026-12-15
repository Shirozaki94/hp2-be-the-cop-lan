using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class Launcher
{
    [STAThread]
    private static int Main(string[] args)
    {
        const string title = "Need for Speed Hot Pursuit 2 LAN";
        try
        {
            string root = AppDomain.CurrentDomain.BaseDirectory;
            string python = Require(root, "Python", "python.exe");
            string mod = Require(root, "Mod", "trace_hp2_race_setup.py");
            bool check = args.Length == 1 && args[0] == "--check";
            string arguments = Quote(mod);
            if (check)
            {
                arguments += " --help";
            }
            else
            {
                string game = Require(root, "Joc", "HP2RampTest.exe");
                string config = Require(root, "HP2 LAN Sync.ini");
                arguments += " " + Quote(game) + " --lan-sync-settings " + Quote(config)
                    + " --native-lan-bot --native-lan-traffic --native-lan-police";
                if (Array.IndexOf(args, "--lan-be-the-cop") >= 0)
                    arguments += " --lan-be-the-cop";
            }

            var start = new ProcessStartInfo(python, arguments)
            {
                WorkingDirectory = root,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardError = true
            };
            using (Process process = Process.Start(start))
            {
                string error = process.StandardError.ReadToEnd();
                process.WaitForExit();
                if (process.ExitCode != 0)
                    throw new InvalidOperationException(String.IsNullOrWhiteSpace(error)
                        ? "Cod de iesire: " + process.ExitCode : error.Trim());
            }
            return 0;
        }
        catch (Exception error)
        {
            if (args.Length != 1 || args[0] != "--check")
                MessageBox.Show(error.Message, title, MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }

    private static string Require(params string[] parts)
    {
        string path = Path.Combine(parts);
        if (!File.Exists(path))
            throw new FileNotFoundException("Lipseste fisierul " + path);
        return path;
    }

    private static string Quote(string path)
    {
        return "\"" + path + "\"";
    }
}

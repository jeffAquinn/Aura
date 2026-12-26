using System.Collections;
using System.Text.Json;
using System.Text.Json.Nodes;
using Aura.Core;

[assembly: Parallelize(Scope = ExecutionScope.MethodLevel)]

namespace Aura.Core.Tests;

/// <summary>One recorded exchange of contract/v1/: a request, and the answer or the event stream.</summary>
public sealed record Example(string Name, JsonElement Request, JsonElement Response, JsonElement? Client)
{
    public int Status => Response.GetProperty("status").GetInt32();
    public bool Streams => Response.TryGetProperty("events", out _);
    public bool Succeeded => Status is >= 200 and < 300;
    public JsonElement Body => Response.GetProperty("body");
    public string Method => Request.GetProperty("method").GetString()!;
    public string Path => Request.GetProperty("path").GetString()!;
}

/// <summary>contract/v1/ at the top of the repository: the wire format a second client is built
/// against, as recorded examples (the Windows design, section 3). The server's tests hold the files
/// to the server and the Mac app's tests hold the Mac app to them. These hold the Windows app's
/// library to the same files, wherever the tests run: the folder is found from the test program.</summary>
public static class Contract
{
    public static readonly string Folder = Find();

    private static string Find()
    {
        for (var at = new DirectoryInfo(AppContext.BaseDirectory); at is not null; at = at.Parent)
        {
            var folder = System.IO.Path.Combine(at.FullName, "contract", "v1");
            if (File.Exists(System.IO.Path.Combine(folder, "core.toml")))
            {
                return folder;
            }
        }
        throw new DirectoryNotFoundException("contract/v1/ wasn't found above the test program.");
    }

    public static readonly IReadOnlyList<Example> Examples =
    [
        .. Directory.GetFiles(Folder, "*.json").Order(StringComparer.Ordinal).Select(file =>
        {
            var read = JsonDocument.Parse(File.ReadAllText(file)).RootElement;
            var name = read.GetProperty("name").GetString()!;
            if (name != System.IO.Path.GetFileNameWithoutExtension(file))
            {
                throw new InvalidDataException($"{file} names itself '{name}'.");
            }
            return new Example(name, read.GetProperty("request"), read.GetProperty("response"),
                read.TryGetProperty("client", out var client) ? client : null);
        }),
    ];

    public static Example Named(string name) => Examples.Single(example => example.Name == name);

    /// <summary>The core routes and the examples each has, from core.toml's [core] table. Its lines
    /// are `"METHOD /path" = ["example", …]`; .NET has no TOML reader and this needs no more.</summary>
    public static readonly IReadOnlyDictionary<string, string[]> CoreRoutes = ReadCore();

    private static Dictionary<string, string[]> ReadCore()
    {
        var routes = new Dictionary<string, string[]>();
        var inCore = false;
        foreach (var line in File.ReadAllLines(System.IO.Path.Combine(Folder, "core.toml")).Select(line => line.Trim()))
        {
            if (line.StartsWith('['))
            {
                inCore = line == "[core]";
            }
            else if (inCore && line.StartsWith('"'))
            {
                var (route, names) = (line.Split('"')[1], line[(line.IndexOf('=') + 1)..]);
                routes.Add(route, JsonSerializer.Deserialize<string[]>(names)!);
            }
        }
        return routes;
    }

    /// <summary>An example writes a word where a value differs from run to run. The words that stand
    /// for something other than text get a value of their type back before the app's types read them.
    /// `&lt;id&gt;`, `&lt;time&gt;` and `&lt;text&gt;` are text already and stay.</summary>
    public static readonly IReadOnlyDictionary<string, string> Words = new Dictionary<string, string>
    {
        ["<number>"] = "0",
        ["<seconds>"] = "1766700000.25",
        ["<flag>"] = "false",
        ["<names>"] = "[]",
    };

    public static string Filled(JsonElement value) => Fill(JsonNode.Parse(value.GetRawText()))?.ToJsonString() ?? "null";

    private static JsonNode? Fill(JsonNode? node) => node switch
    {
        JsonObject o => new JsonObject(o.Select(pair => KeyValuePair.Create(pair.Key, Fill(pair.Value)))),
        JsonArray a => new JsonArray([.. a.Select(Fill)]),
        JsonValue v when v.GetValueKind() == JsonValueKind.String && Words.TryGetValue(v.GetValue<string>(), out var filled) => JsonNode.Parse(filled),
        null => null,
        _ => node.DeepClone(),
    };

    /// <summary>The JSON's fields that the read value has no property for, as paths: `created` at the
    /// top, `reviews[].created` in each item of `reviews`. It walks the two together: an object
    /// against a type's properties, a list against a list, a map against a map. A value the app keeps
    /// as it came (a JsonElement, text, a number) ends the walk.</summary>
    public static SortedSet<string> Unread(JsonElement json, object? value, string at = "")
    {
        var unread = new SortedSet<string>(StringComparer.Ordinal);
        if (value is null or JsonElement or string || value.GetType().IsPrimitive)
        {
            return unread;
        }
        if (json.ValueKind == JsonValueKind.Array && value is IEnumerable items)
        {
            foreach (var (element, item) in json.EnumerateArray().Zip(items.Cast<object?>()))
            {
                unread.UnionWith(Unread(element, item, at + "[]"));
            }
        }
        else if (json.ValueKind == JsonValueKind.Object && value is IDictionary map)
        {
            foreach (var field in json.EnumerateObject())
            {
                unread.UnionWith(Unread(field.Value, map[field.Name], at + "{}"));
            }
        }
        else if (json.ValueKind == JsonValueKind.Object)
        {
            var properties = value.GetType().GetProperties().ToDictionary(property => Wire.Options.PropertyNamingPolicy!.ConvertName(property.Name));
            foreach (var field in json.EnumerateObject())
            {
                var path = at.Length == 0 ? field.Name : $"{at}.{field.Name}";
                if (properties.TryGetValue(field.Name, out var property))
                {
                    unread.UnionWith(Unread(field.Value, property.GetValue(value), path));
                }
                else
                {
                    unread.Add(path);
                }
            }
        }
        return unread;
    }
}

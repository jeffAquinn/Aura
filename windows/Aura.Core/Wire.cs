using System.Text.Json;

namespace Aura.Core;

/// <summary>How the app reads the server's JSON: the server's snake case to these types' names,
/// with nothing let through that a type says it needs and the answer lacks. An answer that isn't
/// what the type expects is an error here, not a half-filled value further on.</summary>
public static class Wire
{
    public static readonly JsonSerializerOptions Options = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        RespectNullableAnnotations = true,
        RespectRequiredConstructorParameters = true,
    };

    public static T Read<T>(string json) =>
        JsonSerializer.Deserialize<T>(json, Options) ?? throw new JsonException($"The answer was null where {typeof(T).Name} was expected.");
}

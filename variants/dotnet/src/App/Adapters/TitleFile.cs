using App.Domain;

namespace App.Adapters;

/// <summary>Reads titles from a UTF-8 text file that holds one title per line.</summary>
public static class TitleFile
{
    /// <summary>Returns the slug of every line of the file that is not blank.</summary>
    public static async Task<IReadOnlyList<Slug>> ReadSlugsAsync(
        string path, CancellationToken cancellationToken = default)
    {
        var lines = await File.ReadAllLinesAsync(path, cancellationToken).ConfigureAwait(false);
        return [.. lines.Where(line => !string.IsNullOrWhiteSpace(line)).Select(Slug.From)];
    }
}

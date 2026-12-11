using App.Adapters;

namespace App.Tests;

public sealed class TitleFileTests : IDisposable
{
    private readonly string path = Path.GetTempFileName();

    [Fact]
    public async Task Every_non_blank_line_becomes_a_slug()
    {
        await File.WriteAllLinesAsync(
            path, ["First Title", "", "   ", "Second: title!"], TestContext.Current.CancellationToken);

        var slugs = await TitleFile.ReadSlugsAsync(path, TestContext.Current.CancellationToken);

        Assert.Equal(["first-title", "second-title"], slugs.Select(slug => slug.Value));
    }

    public void Dispose() => File.Delete(path);
}

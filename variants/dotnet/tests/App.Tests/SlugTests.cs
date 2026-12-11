using App.Domain;

namespace App.Tests;

public class SlugTests
{
    public static TheoryData<string, string> Examples => new()
    {
        { "Hello World", "hello-world" },
        { "  spaced   out  ", "spaced-out" },
        { "Already-a-slug", "already-a-slug" },
        { "Accented été", "accented-ete" },
        { "!!!", "" },
        { "", "" },
    };

    public static TheoryData<string> Samples =>
    [
        "Hello World",
        "Ångström – units",
        "tabs\tand\nnewlines",
        "--leading and trailing--",
        "日本語 only",
        "MiXeD 123 Case",
    ];

    [Theory]
    [MemberData(nameof(Examples))]
    public void Slug_matches_the_expected_text(string text, string expected) =>
        Assert.Equal(expected, Slug.From(text).Value);

    [Theory]
    [MemberData(nameof(Samples))]
    public void Slug_contains_only_lowercase_words_joined_by_single_hyphens(string text) =>
        Assert.Matches("^([a-z0-9]+(-[a-z0-9]+)*)?$", Slug.From(text).Value);

    [Theory]
    [MemberData(nameof(Samples))]
    public void Slug_of_a_slug_is_unchanged(string text)
    {
        var once = Slug.From(text);
        Assert.Equal(once, Slug.From(once.Value));
    }

    [Fact]
    public void Null_text_is_rejected() =>
        Assert.Throws<ArgumentNullException>(() => Slug.From(null!));

    [Fact]
    public void Slug_prints_as_its_value() =>
        Assert.Equal("hello-world", Slug.From("Hello World").ToString());
}

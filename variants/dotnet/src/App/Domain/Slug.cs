using System.Text;

namespace App.Domain;

/// <summary>A lowercase ASCII identifier whose words are separated by single hyphens.</summary>
public sealed record Slug
{
    private Slug(string value) => Value = value;

    /// <summary>Gets the slug text, which is empty when the source had no ASCII letters or digits.</summary>
    public string Value { get; }

    /// <summary>Builds the slug of a text, dropping accents and other non-ASCII characters.</summary>
    public static Slug From(string text)
    {
        ArgumentNullException.ThrowIfNull(text);
        var builder = new StringBuilder(text.Length);
        var separatorPending = false;
        foreach (var character in text.Normalize(NormalizationForm.FormKD))
        {
            if (!char.IsAscii(character))
            {
                continue;
            }

            if (!char.IsAsciiLetterOrDigit(character))
            {
                separatorPending = true;
                continue;
            }

            if (separatorPending && builder.Length > 0)
            {
                builder.Append('-');
            }

            builder.Append(char.ToLowerInvariant(character));
            separatorPending = false;
        }

        return new Slug(builder.ToString());
    }

    /// <inheritdoc />
    public override string ToString() => Value;
}

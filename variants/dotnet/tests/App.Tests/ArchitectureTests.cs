using App.Domain;
using NetArchTest.Rules;

namespace App.Tests;

// The domain is the core of the ports-and-adapters layout: it must not reach adapters or I/O.
public class ArchitectureTests
{
    private const string DomainNamespace = "App.Domain";

    private static readonly string[] ForbiddenInDomain =
    [
        "App.Adapters",
        "System.IO",
        "System.Net",
        "System.Data",
        "System.Console",
    ];

    [Fact]
    public void Domain_namespace_contains_types()
    {
        // Guards the rule below against passing vacuously after a namespace rename.
        var domainTypes = Types.InAssembly(typeof(Slug).Assembly)
            .That().ResideInNamespace(DomainNamespace)
            .GetTypes();

        Assert.NotEmpty(domainTypes);
    }

    [Fact]
    public void Domain_does_not_depend_on_adapters_or_io()
    {
        var result = Types.InAssembly(typeof(Slug).Assembly)
            .That().ResideInNamespace(DomainNamespace)
            .ShouldNot().HaveDependencyOnAny(ForbiddenInDomain)
            .GetResult();

        Assert.True(
            result.IsSuccessful,
            "Domain types with forbidden dependencies: "
                + string.Join(", ", result.FailingTypeNames ?? []));
    }
}

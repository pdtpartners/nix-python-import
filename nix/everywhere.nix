final: prev:

# Index every environment: for each interpreter that overlay.nix decorates,
# withPackages and buildEnv become the withPackagesIndexed and
# buildEnvIndexed it adds, so every Python environment in the package set is
# indexed, with no opt-out. Unlike that overlay, this changes the store path
# of every environment, and so of everything built with one, which is much
# of nixpkgs. Interpreters and packages keep their store paths, and
# interpreters that cannot build indexes keep their environments.
{
  pythonInterpreters = builtins.mapAttrs (
    _: python:
    if python ? withPackagesIndexed then
      python.overrideAttrs (
        _: prevAttrs: {
          passthru = prevAttrs.passthru // {
            buildEnv = prevAttrs.passthru.buildEnvIndexed;
            withPackages = prevAttrs.passthru.withPackagesIndexed;
          };
        }
      )
    else
      python
  ) (import ./overlay.nix final prev).pythonInterpreters;
}

final: prev:

# Replace both environment builders wherever the default overlay added
# indexed versions. This also changes the store paths of packages that
# use a Python environment during their build.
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

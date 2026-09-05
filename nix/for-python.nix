# Decorate one interpreter with buildEnvIndexed and withPackagesIndexed.
# Indexes are built by running the interpreter, so it must be a native
# CPython 3.
#
# Both are passthru attributes next to buildEnv and withPackages.
# mkDerivation excludes passthru from the derivation, so every store path is
# unchanged, and passthru survives both toPythonModule, which threads the
# interpreter into its package set as ps.python, and interpreter overrides,
# because makeOverridable reapplies overrideAttrs functions after
# python.override.
{ pkgs, python }:
let
  supported =
    (python.implementation or null) == "cpython"
    && (python.isPy3k or false)
    && pkgs.stdenv.buildPlatform.config == pkgs.stdenv.hostPlatform.config
    && (python.stdenv.hostPlatform.config or null) == pkgs.stdenv.hostPlatform.config;
in
if !(pkgs.lib.isDerivation python) || python ? withPackagesIndexed || !supported then
  python
else
  python.overrideAttrs (
    finalAttrs: prevAttrs:
    let
      indexed = import ./indexed-env.nix {
        inherit pkgs;
        python = finalAttrs.finalPackage;
        inherit (prevAttrs.passthru) buildEnv;
      };
    in
    {
      passthru = prevAttrs.passthru // {
        buildEnvIndexed = indexed;
        withPackagesIndexed =
          packages: indexed.override { extraLibs = packages finalAttrs.finalPackage.pkgs; };
      };
    }
  )

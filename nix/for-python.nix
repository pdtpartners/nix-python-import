# Use native CPython 3 only. The build runs the interpreter to compile
# bytecode, and the importer relies on CPython internals.
#
# Adding the builders to passthru keeps the interpreter's derivation
# unchanged. toPythonModule preserves them on ps.python, and makeOverridable
# reapplies overrideAttrs after python.override.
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

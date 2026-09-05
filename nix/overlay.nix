final: prev:

# Add buildEnvIndexed and withPackagesIndexed to each interpreter's passthru
# (see for-python.nix). mkDerivation excludes passthru from the derivation,
# so the overlay cannot change any store path and nothing downstream rebuilds.
#
# Only pythonInterpreters is overridden. Nixpkgs defines the top-level
# interpreter attributes (python3, python312, ...) by inheriting from the
# final fixed point's pythonInterpreters, so they pick up the decoration
# automatically, as do interpreter self references such as
# python3.pkgs.python. Interpreters that cannot build indexes, such as
# cross-compiled ones, are returned unchanged.
{
  pythonInterpreters = builtins.mapAttrs (
    _: python:
    import ./for-python.nix {
      pkgs = final;
      inherit python;
    }
  ) prev.pythonInterpreters;
}

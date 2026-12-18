final: prev:

# Nixpkgs derives python3, python312 and the other top-level names from
# final.pythonInterpreters. Adding the builders here also makes them
# available through references such as python3.pkgs.python.
{
  pythonInterpreters = builtins.mapAttrs (
    _: python:
    import ./for-python.nix {
      pkgs = final;
      inherit python;
    }
  ) prev.pythonInterpreters;
}

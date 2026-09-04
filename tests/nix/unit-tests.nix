{
  pkgs,
  python,
}:

# The unit tests as a flake check.
let
  source = pkgs.lib.fileset.toSource {
    root = ../..;
    fileset = pkgs.lib.fileset.unions [
      ../../nix_importer.py
      ../support.py
      ../test_importer.py
      ../test_pack.py
    ];
  };
in
pkgs.runCommand "nix-python-import-unit-tests" { } ''
  cd ${source}
  ${python.interpreter} -m unittest discover --verbose --start-directory tests
  mkdir "$out"
''

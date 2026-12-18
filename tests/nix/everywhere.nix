{
  nixpkgs,
  overlayEverywhere,
  system,
  upstreamPkgs,
}:

let
  pkgs = import nixpkgs {
    inherit system;
    overlays = [ overlayEverywhere ];
  };
  python = pkgs.python3;
  six = ps: [ ps.six ];
  environment = python.withPackages six;
  direct = python.buildEnv.override {
    extraLibs = six python.pkgs;
    ignoreCollisions = true;
  };
  # writePython3Bin builds its own environment inside nixpkgs.
  script = pkgs.writers.writePython3Bin "everywhere-script" { libraries = six python.pkgs; } ''
    import six
    import nix_importer

    assert isinstance(six.__loader__, nix_importer.Loader)
    print("script ok")
  '';
in
assert python.outPath == upstreamPkgs.python3.outPath;
assert python.pkgs.six.outPath == upstreamPkgs.python3.pkgs.six.outPath;
assert environment.drvPath == (python.withPackagesIndexed six).drvPath;
assert environment.drvPath != (upstreamPkgs.python3.withPackages six).drvPath;
# Both references back to Python should still use the indexed builders.
assert (environment.python.withPackages six).drvPath == environment.drvPath;
assert (python.pkgs.python.withPackages six).drvPath == environment.drvPath;
pkgs.runCommand "nix-python-import-everywhere-check" { } ''
  for python in ${environment}/bin/python ${direct}/bin/python; do
    "$python" -c 'import six, nix_importer; assert isinstance(six.__loader__, nix_importer.Loader)'
  done
  ${script}/bin/everywhere-script | grep -Fx "script ok"
  mkdir "$out"
''

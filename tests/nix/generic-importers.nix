{ pkgs }:

let
  interpreterNames = builtins.filter (
    name: builtins.hasAttr name pkgs && pkgs.${name} ? withPackagesIndexed
  ) (builtins.attrNames pkgs.pythonInterpreters);
  probes = map (
    name:
    let
      python = pkgs.${name};
      registryPython = pkgs.pythonInterpreters.${name};
    in
    assert registryPython ? withPackagesIndexed;
    assert python.drvPath == registryPython.drvPath;
    {
      inherit python;
      importer = pkgs.callPackage ../../nix/importer.nix { inherit python; };
    }
  ) interpreterNames;
in
assert probes != [ ];
pkgs.runCommand "nix-python-import-generic-importers" { } ''
  set -eu
  ${pkgs.lib.concatMapStringsSep "\n" (probe: ''
    ${probe.python.interpreter} -I -S -c '
    import sys
    sys.path.insert(0, "${probe.importer}/${probe.python.sitePackages}")
    import nix_importer
    '
  '') probes}
  mkdir "$out"
''

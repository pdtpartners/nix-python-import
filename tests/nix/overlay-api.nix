{
  pkgs,
  upstreamPkgs,
}:

let
  upstreamPython = upstreamPkgs.python3;
  python = pkgs.python3;
  registryName = upstreamPython.pythonAttr;
  upstreamRegistryPython = upstreamPkgs.pythonInterpreters.${registryName};
  registryPython = pkgs.pythonInterpreters.${registryName};
  upstreamStandardPython = upstreamPython.withPackages (_: [ ]);
  standardPython = python.withPackages (_: [ ]);
  upstreamRegistryStandard = upstreamRegistryPython.withPackages (_: [ ]);
  registryStandard = registryPython.withPackages (_: [ ]);
  customizedRegistryPython = registryPython.override {
    packageOverrides = pyFinal: _: {
      nixPythonImportRegistryApiSelf = pyFinal.python;
    };
  };
  registryIndexed = customizedRegistryPython.withPackagesIndexed (
    ps:
    assert ps.python == customizedRegistryPython;
    assert ps.nixPythonImportRegistryApiSelf == customizedRegistryPython;
    # The decoration threads into the package set fixed point like
    # withPackages does.
    assert ps.python ? withPackagesIndexed;
    [ ]
  );
in
assert python.outPath == upstreamPython.outPath;
assert python.buildEnv.drvPath == upstreamPython.buildEnv.drvPath;
assert standardPython.drvPath == upstreamStandardPython.drvPath;
# Downstream consumers of the interpreter must not rebuild under the overlay.
assert pkgs.python3Packages.setuptools.drvPath == upstreamPkgs.python3Packages.setuptools.drvPath;
assert pkgs.gobject-introspection.drvPath == upstreamPkgs.gobject-introspection.drvPath;
assert python ? withPackagesIndexed;
assert registryPython.outPath == upstreamRegistryPython.outPath;
assert registryPython.buildEnv.drvPath == upstreamRegistryPython.buildEnv.drvPath;
assert registryStandard.drvPath == upstreamRegistryStandard.drvPath;
assert registryPython ? withPackagesIndexed;
assert customizedRegistryPython.pkgs.python == customizedRegistryPython;
assert registryIndexed.python == customizedRegistryPython;
pkgs.runCommand "nix-python-import-overlay-api-check" { } ''
  set -eu
  ${registryIndexed}/bin/python -c '
  import sys, nix_importer
  assert any(isinstance(hook, nix_importer.Index) for hook in sys.path_hooks)
  '
  mkdir "$out"
''

{
  forPython,
  pkgs,
}:

# forPython decorates one interpreter without an overlay, preserving its
# store path and threading withPackagesIndexed through package overrides.
let
  python = pkgs.python3;

  fixture =
    pkgs.runCommand "nix-python-import-library-fixture"
      {
        outputs = [
          "out"
          "doc"
        ];
      }
      ''
        mkdir -p "$out/${python.sitePackages}"
        echo 'VALUE = "custom-package-override"' \
          > "$out/${python.sitePackages}/nixpy_library_fixture.py"

        mkdir -p "$doc/share/nixpy-library"
        touch "$doc/share/nixpy-library/doc-marker"
      '';

  indexedPython = forPython {
    inherit pkgs python;
  };

  customizedPython = indexedPython.override {
    packageOverrides = pyFinal: _: {
      nixPythonImportLibraryFixture = pyFinal.toPythonModule fixture;
      nixPythonImportLibrarySelf = pyFinal.python;
    };
  };

  fixturePackages =
    ps:
    assert ps.python == customizedPython;
    assert ps.nixPythonImportLibrarySelf == customizedPython;
    [ ps.nixPythonImportLibraryFixture ];
  indexedEnvironment = (customizedPython.withPackagesIndexed fixturePackages).override {
    extraOutputsToInstall = [ "doc" ];
    postBuild = ''
      touch "$out/nixpy-post-build-marker"
    '';
    ignoreCollisions = true;
    permitUserSite = true;
    makeWrapperArgs = [ "--set NIXPY_LIBRARY_CALLER preserved" ];
  };
in
assert !(python ? withPackagesIndexed);
assert indexedPython ? withPackagesIndexed;
assert indexedPython.outPath == python.outPath;
assert indexedPython.buildEnv.drvPath == python.buildEnv.drvPath;
assert (indexedPython.withPackages (_: [ ])).drvPath == (python.withPackages (_: [ ])).drvPath;
assert customizedPython ? withPackagesIndexed;
assert customizedPython.pkgs.python == customizedPython;
assert customizedPython.pkgs.nixPythonImportLibrarySelf == customizedPython;
assert indexedEnvironment.python == customizedPython;
pkgs.runCommand "nix-python-import-library-api-check" { } ''
  set -eu

  test -e ${indexedEnvironment}/nixpy-post-build-marker
  test -e ${indexedEnvironment}/share/nixpy-library/doc-marker

  ${indexedEnvironment}/bin/python -c '
  import os
  import nix_importer
  import nixpy_library_fixture

  assert nixpy_library_fixture.VALUE == "custom-package-override"
  assert isinstance(nixpy_library_fixture.__loader__, nix_importer.Loader)
  assert os.environ["NIXPY_LIBRARY_CALLER"] == "preserved"
  assert "PYTHONNOUSERSITE" not in os.environ
  '

  mkdir "$out"
''

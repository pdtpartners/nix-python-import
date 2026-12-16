{
  pkgs,
  python,
}:

# The .pth file activates the importer for the interpreter, its console
# scripts and symlinked profiles, and the index covers the final tree.
let
  override = pkgs.writeTextDir "activation_override.py" ''
    VALUE = "override"
  '';

  # A console script runs the interpreter itself, so its standard library is
  # found at the recorded store path rather than under the environment.
  console = pkgs.writeText "activation-console" ''
    #!${python.interpreter}
    import linecache, nix_importer, activation_fixture
    assert isinstance(linecache.__loader__, nix_importer.Loader), linecache.__loader__
    assert isinstance(activation_fixture.__loader__, nix_importer.Loader)
    print("console ok")
  '';

  fixture = python.pkgs.toPythonModule (
    pkgs.runCommand "activation-fixture" { } ''
      site="$out/${python.sitePackages}"
      mkdir -p "$site"
      echo 'VALUE = "fixture"' > "$site/activation_fixture.py"
      echo 'import activation_fixture' > "$site/50-activation-fixture.pth"
      install -Dm755 ${console} "$out/bin/activation-console"
    ''
  );

  indexed = (python.withPackagesIndexed (_: [ fixture ])).override {
    postBuild = ''
      echo 'VALUE = "post-build"' > "$out/${python.sitePackages}/activation_post_build.py"
    '';
  };

  second = python.withPackagesIndexed (_: [
    (python.pkgs.toPythonModule (
      pkgs.writeTextDir "${python.sitePackages}/activation_second.py" ''
        VALUE = "second"
      ''
    ))
  ]);
in
pkgs.runCommand "nix-python-import-activation-check" { } ''
  # PYTHONPATH keeps priority. The fixture, imported by its own .pth file
  # after ours, and the module added by postBuild come from the index.
  PYTHONPATH=${override} ${indexed}/bin/python -c '
  import sys, nix_importer, activation_override, activation_fixture, activation_post_build
  assert activation_override.VALUE == "override"
  assert not isinstance(activation_override.__loader__, nix_importer.Loader)
  assert sum(isinstance(hook, nix_importer.Index) for hook in sys.path_hooks) == 2
  assert isinstance(activation_fixture.__loader__, nix_importer.Loader)
  assert isinstance(activation_post_build.__loader__, nix_importer.Loader)
  '

  # A symlinked profile serves the standard library and packages under its own prefix.
  ln -s ${indexed} "$TMPDIR/profile"
  "$TMPDIR/profile/bin/python" -c '
  import os, sys, linecache, nix_importer, activation_fixture
  profile = os.environ["TMPDIR"] + "/profile"
  assert {profile + "/${python.sitePackages}", "${indexed}/${python.sitePackages}"} in (
      hook.roots for hook in sys.path_hooks if isinstance(hook, nix_importer.Index)
  )
  assert isinstance(linecache.__loader__, nix_importer.Loader)
  assert linecache.__file__.startswith(profile + "/"), linecache.__file__
  assert isinstance(activation_fixture.__loader__, nix_importer.Loader)
  assert activation_fixture.__file__.startswith(profile + "/"), activation_fixture.__file__
  '

  ${indexed}/bin/activation-console | grep -Fx "console ok"

  # A second environment on NIX_PYTHONPATH serves its own modules, and
  # leaves those of the first working.
  NIX_PYTHONPATH=${second}/${python.sitePackages} "$TMPDIR/profile/bin/python" -c '
  import sys, nix_importer, activation_fixture, activation_second
  assert sum(isinstance(hook, nix_importer.Index) for hook in sys.path_hooks) == 4
  assert isinstance(activation_fixture.__loader__, nix_importer.Loader)
  assert isinstance(activation_second.__loader__, nix_importer.Loader)
  assert activation_second.__file__.startswith("${second}/"), activation_second.__file__
  '

  # NIX_PYTHON_IMPORT=0 turns the importer off.
  NIX_PYTHON_IMPORT=0 ${indexed}/bin/python -c '
  import sys, activation_fixture
  assert not any(type(hook).__module__ == "nix_importer" for hook in sys.path_hooks)
  assert type(activation_fixture.__loader__).__module__ != "nix_importer"
  '
  mkdir "$out"
''

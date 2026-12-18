{
  pkgs,
  python,
}:

let
  override = pkgs.writeTextDir "activation_override.py" ''
    VALUE = "override"
  '';

  # The shebang points straight to the interpreter. The standard library
  # index must recognize the interpreter's own store path.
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
in
pkgs.runCommand "nix-python-import-activation-check" { } ''
  # PYTHONPATH still wins. The fixture's .pth file runs after ours, so
  # even its early import should use the index.
  PYTHONPATH=${override} ${indexed}/bin/python -c '
  import sys, nix_importer, activation_override, activation_fixture, activation_post_build
  assert activation_override.VALUE == "override"
  assert not isinstance(activation_override.__loader__, nix_importer.Loader)
  assert sum(isinstance(hook, nix_importer.Index) for hook in sys.path_hooks) == 2
  assert isinstance(activation_fixture.__loader__, nix_importer.Loader)
  assert isinstance(activation_post_build.__loader__, nix_importer.Loader)
  '

  # Both indexes must preserve the profile prefix in __file__.
  ln -s ${indexed} "$TMPDIR/profile"
  "$TMPDIR/profile/bin/python" -c '
  import os, linecache, nix_importer, activation_fixture
  profile = os.environ["TMPDIR"] + "/profile"
  assert nix_importer.PREFIX == profile, nix_importer.PREFIX
  assert isinstance(linecache.__loader__, nix_importer.Loader)
  assert linecache.__file__.startswith(profile + "/"), linecache.__file__
  assert isinstance(activation_fixture.__loader__, nix_importer.Loader)
  assert activation_fixture.__file__.startswith(profile + "/"), activation_fixture.__file__
  '

  ${indexed}/bin/activation-console | grep -Fx "console ok"
  mkdir "$out"
''

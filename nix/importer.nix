{ python, runCommand }:

# nix_importer as a Python package, byte-compiled so that importing it from
# the .pth file never has to compile source.
python.pkgs.toPythonModule (
  runCommand "${python.libPrefix}-nix-python-import" { } ''
    site="$out/${python.sitePackages}"
    install -Dm644 ${../nix_importer.py} "$site/nix_importer.py"
    ${python.interpreter} -m compileall -q --invalidation-mode unchecked-hash "$site"
  ''
)

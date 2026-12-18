{ python, runCommand }:

# The .pth file imports nix_importer before any index is available.
# Compile it here so Python can load its bytecode at startup.
python.pkgs.toPythonModule (
  runCommand "${python.libPrefix}-nix-python-import" { } ''
    site="$out/${python.sitePackages}"
    install -Dm644 ${../nix_importer.py} "$site/nix_importer.py"
    ${python.interpreter} -m compileall -q --invalidation-mode unchecked-hash "$site"
  ''
)

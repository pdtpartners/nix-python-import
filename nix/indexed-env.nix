{
  pkgs,
  python,
  buildEnv,
}:

# python.withPackagesIndexed: python.withPackages plus an index of every
# module in the environment, activated from a .pth file in its site-packages.
let
  inherit (pkgs) lib;
  importer = pkgs.callPackage ./importer.nix { inherit python; };

  # Index the modules under prefix/directory, copying bytecode from other indexes.
  index =
    name: prefix: directory: reuse:
    pkgs.runCommand "${name}-index" { } ''
      ${python.interpreter} ${../nix_importer.py} ${prefix} ${directory} "$out" ${toString reuse}
    '';

  # One index per interpreter for its standard library, and one per package
  # for its site-packages. Both are shared by every environment using them.
  stdlib = index "${python.name}-stdlib" python (dirOf python.sitePackages) [ ];
  package = package: index package.name package python.sitePackages [ ];

  indexedEnv = lib.makeOverridable (
    {
      extraLibs ? [ ],
      postBuild ? "",
      ...
    }@args:
    let
      packages = [ importer ] ++ extraLibs;
      indexes = map package (python.pkgs.requiredPythonModules packages);
      site = "$out/${python.sitePackages}";
    in
    buildEnv.override (
      args
      // {
        extraLibs = packages;
        # Runs after the user's postBuild, so the index sees the final tree.
        # The importer's links into its own package are replaced by copies
        # and the standard library index is copied too, so importing pure
        # Python modules touches no store path but the environment's and
        # the interpreter's.
        postBuild = postBuild + ''
          for link in "${site}"/nix_importer.py "${site}"/__pycache__/nix_importer.*.pyc; do
            cp --remove-destination "$(readlink "$link")" "$link"
          done
          cp ${stdlib} "${site}/nix_importer_stdlib.idx"
          ${python.interpreter} ${../nix_importer.py} "$out" ${python.sitePackages} \
            "${site}/nix_importer.idx" ${toString indexes}
          echo "import nix_importer; nix_importer.install('${site}/nix_importer_stdlib.idx', '${site}/nix_importer.idx')" \
            > "${site}/00-nix-python-import.pth"
        '';
      }
    )
  ) { };
in
packages: indexedEnv.override { extraLibs = packages python.pkgs; }

{
  pkgs,
  python,
  buildEnv,
}:

# python.buildEnvIndexed: python.buildEnv plus an index of every module in
# the environment, activated from a .pth file in its site-packages. Like
# buildEnv, it takes its arguments through override.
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
in
lib.makeOverridable (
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
        # site runs the .pth file with sitedir naming the site-packages it
        # found it in, as Python spells it on sys.path: a symlinked profile
        # names its own. Naming the indexes by it serves the environment
        # under that spelling, and only this environment.
        echo "import nix_importer; nix_importer.install(sitedir + '/nix_importer_stdlib.idx', sitedir + '/nix_importer.idx')" \
          > "${site}/00-nix-python-import.pth"
      '';
    }
  )
) { }

{
  pkgs,
  python,
  buildEnv,
}:

# Keep buildEnv's calling convention so callers can pass options through
# buildEnvIndexed.override.
let
  inherit (pkgs) lib;
  importer = pkgs.callPackage ./importer.nix { inherit python; };

  index =
    name: prefix: directory: reuse:
    pkgs.runCommand "${name}-index" { } ''
      ${python.interpreter} ${../nix_importer.py} ${prefix} ${directory} "$out" ${toString reuse}
    '';

  # Separate derivations let environments share the cost of compiling
  # the standard library and any packages they have in common.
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
      # Index the final tree, including files added by the caller's postBuild.
      # Copy the importer and the standard library index into the environment
      # so startup won't fetch extra store paths on a remote store.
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

{
  nixpkgs,
  overlay,
  pkgs,
  python,
  system,
}:
let
  project = import ../..;
  upstreamPkgs = nixpkgs.legacyPackages.${system};

  # stack.py checks which loader handled each import and tracks file access.
  stack =
    name: packages: modules:
    pkgs.runCommand "nix-python-import-${name}-check" { } ''
      ${python.withPackagesIndexed packages}/bin/python ${../stack.py} ${toString modules}
      mkdir "$out"
    '';
in
{
  library-api = import ./library-api.nix {
    pkgs = upstreamPkgs;
    inherit (project) forPython;
  };

  cross-api = import ./cross-api.nix {
    inherit nixpkgs overlay system;
    inherit (project) forPython;
  };

  everywhere = import ./everywhere.nix {
    inherit nixpkgs system upstreamPkgs;
    inherit (project) overlayEverywhere;
  };

  generic-importers = import ./generic-importers.nix { inherit pkgs; };

  overlay-api = import ./overlay-api.nix { inherit pkgs upstreamPkgs; };

  activation = import ./activation.nix { inherit pkgs python; };

  unit-tests = import ./unit-tests.nix { inherit pkgs python; };

  scientific-stack =
    stack "scientific"
      (ps: [
        ps.numpy
        ps.scipy
        ps.scikit-learn
        ps.pandas
        ps.statsmodels
      ])
      [
        "numpy"
        "scipy"
        "pandas"
        "sklearn"
        # This imports statsmodels.__init__ as a separate module.
        "statsmodels.api"
      ];
}
// pkgs.lib.optionalAttrs (system == "x86_64-linux") {
  torch-stack =
    stack "torch"
      (ps: [
        ps.torch
        ps.torchvision
        ps.numpy
      ])
      [
        "torch"
        "torchvision"
      ];
}

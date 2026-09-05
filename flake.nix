{
  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs =
    { nixpkgs, ... }:
    let
      project = import ./default.nix;
      systems = [
        "aarch64-darwin"
        "aarch64-linux"
        "x86_64-darwin"
        "x86_64-linux"
      ];
      systemOutputs = nixpkgs.lib.genAttrs systems (
        system:
        import ./nix/outputs.nix {
          inherit nixpkgs system;
          inherit (project) overlay;
        }
      );
      forAllSystems = getOutput: nixpkgs.lib.mapAttrs (_: getOutput) systemOutputs;
    in
    {
      lib.forPython = project.forPython;
      overlays.default = project.overlay;
      overlays.everywhere = project.overlayEverywhere;

      packages = forAllSystems (outputs: outputs.packages);
      apps = forAllSystems (outputs: outputs.apps);
      checks = forAllSystems (outputs: outputs.checks);
      devShells = forAllSystems (outputs: { default = outputs.devShell; });
    };
}

{
  description = "gpucc-ROCm-HIP — Experimental GPU-based C compiler ported to AMD ROCm / HIP";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/0a961f2ba865a8881a7689536f72d7a37a9b0c9b";

  outputs = { self, nixpkgs }:
    let
      system = "x86_64-linux";
      pkgs = import nixpkgs { inherit system; };
    in
    {
      devShells.${system}.default = pkgs.mkShell {
        packages = with pkgs; [
          rocmPackages.clr
          rocmPackages.hipcub
          rocmPackages.rocprim
          rocmPackages.rocminfo
          gnumake
          gcc
          binutils
          python3
          qemu
          lz4
          cpio
          gzip
          zstd
          which
        ];

        HIPCUB_INCLUDE = "${pkgs.rocmPackages.hipcub}/include";
        ROCPRIM_INCLUDE = "${pkgs.rocmPackages.rocprim}/include";
        ROCM_CLR_PATH = "${pkgs.rocmPackages.clr}";
        ROCM_DEVICE_LIB_PATH = "${pkgs.rocmPackages.rocm-device-libs}/amdgcn/bitcode";
      };
    };
}

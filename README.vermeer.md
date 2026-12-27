# Redmi K70 / POCO F6 Pro

Linux support for Xiaomi `vermeer` with Qualcomm SM8550. The board profile
provides display and touch, Wi-Fi and Bluetooth, audio, battery telemetry,
sensors, cameras, Goodix fingerprint resources and PM8550B haptics.

## Build

```sh
export ARCH=arm64 LLVM=1
export KBUILD_BUILD_USER=zuwwiks LOCALVERSION=
make O=output rustavailable
make O=output defconfig
make O=output sm8550.config
make O=output -j"$(nproc)" Image.gz dtbs modules
make O=output INSTALL_MOD_PATH="$PWD/out-modules" modules_install
```

The 7.4 tree uses the Rust Binder driver. Install LLVM, Rust, the matching
Rust source component and bindgen before building. Use a bindgen version of
at least 0.72.1 with libclang 22. The Btrfs driver is built in for direct
boot of the Gentoo root filesystem.

The board description is `arch/arm64/boot/dts/qcom/sm8550-xiaomi-vermeer.dts`.
The configuration fragment is `arch/arm64/configs/sm8550.config`.
Package Image.gz and the full board DTB with the device's boot-image tools.
Install the modules from the same build in the root filesystem.

The configuration reserves 256 MiB of CMA for fingerprint firmware and DMA
allocations. The U-Boot control tree is separate from this kernel's DTB.
The root partition belongs in the boot configuration, rather than the DTS.

For Gentoo on internal UFS, load the DSP driver from the mounted root
filesystem, where the complete ADSP and CDSP firmware is installed:

```sh
dracut --kver 7.4.0-vermeer --omit qcom-adsp \
    --omit-drivers qcom_q6v5_pas initramfs.img
```

If the DSP driver is included in the initramfs, include the firmware files
and their split segments. A probe before those files are available can
leave audio, battery telemetry and sensors offline.

For early Adreno A740 initialization, put `qcom/a740_sqe.fw`,
`qcom/gmu_gen70200.bin` and `qcom/sm8550/a740_zap.mbn` together in the
initramfs. The GMU can start before GPU initialization fails on a missing
ZAP shader.

## Userspace

Firmware and userspace must match the kernel interfaces. Fingerprint
operation needs the signed Goodix trusted application and its userspace
service. Panel illumination is coordinated through the panel's fingerprint
interface. Sensor orientation and desktop rotation are handled in userspace.

Iris supports the buffer handling and codec controls used by the Qualcomm
VA-API driver. Hardware decoding also requires that driver and a supported
browser or media-player configuration.

| Repository | Purpose |
| --- | --- |
| [vermeer-audio](https://github.com/zuwwik/vermeer-audio) | Audio firmware, UCM and session routing |
| [vermeer-camera](https://github.com/zuwwik/vermeer-camera) | Camera tuning and runtime |
| [vermeer-libcamera](https://github.com/zuwwik/vermeer-libcamera) | Sensor helpers and native image processing |
| [vermeer-plasma-camera](https://github.com/zuwwik/vermeer-plasma-camera) | Camera application integration |
| [vermeer-userspace](https://github.com/zuwwik/vermeer-userspace) | Sensors, haptics and rootfs integration |

## Board profile

MPSS, IPA, modem SMP2P and modem voice routing are enabled by default.
They require matching firmware and valid device calibration. Device-specific
configurations without cellular service can disable the modem in a local DTB
and set the sound module parameter `modem_voice=0`.

FastRPC retains DMA allocations and their context banks until the DSP has
stopped. GLINK FIFO ordering and GPR callback lifetimes are synchronized
across service removal and remote-processor recovery.

The panel exposes 60, 90 and 120 Hz modes. Enabled cameras are OVX8000 main,
OV16A1Q front and IMX355 ultrawide. The GC02M1 macro module is not enabled.
Main-camera autofocus uses contrast; full-resolution 50 MP capture, OIS,
HDR and Qualcomm ICP processing are not implemented.

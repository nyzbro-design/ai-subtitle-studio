from __future__ import annotations

import ctypes
import gc
import os
import platform
import shutil
import subprocess
import sys

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
from dataclasses import asdict, dataclass
from typing import Optional

import psutil

try:
    import pynvml  # provided by nvidia-ml-py
    _HAS_PYNVML = True
except Exception:
    pynvml = None  # type: ignore
    _HAS_PYNVML = False

try:
    import ctranslate2
    _HAS_CT2 = True
except Exception:
    ctranslate2 = None  # type: ignore
    _HAS_CT2 = False


@dataclass
class HardwareSnapshot:
    cpu_name: str
    cpu_cores: int
    cpu_percent: float
    ram_total_gb: float
    ram_used_gb: float
    ram_available_gb: float
    ram_percent: float
    gpu_detected: bool
    gpu_name: str
    gpu_utilization_pct: float
    vram_total_mb: float
    vram_used_mb: float
    vram_free_mb: float
    vram_percent: float
    cuda_compatible: bool
    nvenc_available: bool
    recommended_device: str
    recommended_compute_type: str
    recommended_model: str
    pressure_level: str  # "ok" | "elevated" | "critical"

    def to_dict(self) -> dict:
        return asdict(self)


class HardwareMonitor:
    """Detects NVIDIA GPU, VRAM, RAM, NVENC, and enforces OOM prevention."""

    def __init__(self) -> None:
        self._nvml_initialized = False
        self._nvml_handle = None
        self._nvenc_cached: Optional[bool] = None
        self._cuda_cached: Optional[bool] = None
        self._init_nvml()

    def _init_nvml(self) -> None:
        if not _HAS_PYNVML:
            return
        try:
            pynvml.nvmlInit()
            count = pynvml.nvmlDeviceGetCount()
            if count > 0:
                self._nvml_handle = pynvml.nvmlDeviceGetHandleByIndex(0)
                self._nvml_initialized = True
        except Exception:
            self._nvml_initialized = False
            self._nvml_handle = None

    def _query_gpu_nvml(self) -> Optional[dict]:
        if not self._nvml_initialized or self._nvml_handle is None:
            return None
        try:
            name = pynvml.nvmlDeviceGetName(self._nvml_handle)
            if isinstance(name, bytes):
                name = name.decode("utf-8", errors="replace")
            mem = pynvml.nvmlDeviceGetMemoryInfo(self._nvml_handle)
            util = pynvml.nvmlDeviceGetUtilizationRates(self._nvml_handle)
            total_mb = mem.total / (1024 * 1024)
            used_mb = mem.used / (1024 * 1024)
            free_mb = mem.free / (1024 * 1024)
            pct = (used_mb / total_mb * 100.0) if total_mb > 0 else 0.0
            return {
                "gpu_detected": True,
                "gpu_name": name,
                "gpu_utilization_pct": float(util.gpu),
                "vram_total_mb": round(total_mb, 1),
                "vram_used_mb": round(used_mb, 1),
                "vram_free_mb": round(free_mb, 1),
                "vram_percent": round(pct, 1),
            }
        except Exception:
            return None

    def _query_gpu_nvidia_smi(self) -> Optional[dict]:
        smi = shutil.which("nvidia-smi")
        if not smi:
            return None
        try:
            res = subprocess.run(
                [
                    smi,
                    "--query-gpu=name,utilization.gpu,memory.total,memory.used,memory.free",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=3,
                creationflags=_NO_WINDOW,
            )
            if res.returncode != 0 or not res.stdout.strip():
                return None
            line = res.stdout.strip().splitlines()[0]
            parts = [p.strip() for p in line.split(",")]
            if len(parts) < 5:
                return None
            name = parts[0]
            util = float(parts[1]) if parts[1].replace(".", "", 1).isdigit() else 0.0
            total_mb = float(parts[2])
            used_mb = float(parts[3])
            free_mb = float(parts[4])
            pct = (used_mb / total_mb * 100.0) if total_mb > 0 else 0.0
            return {
                "gpu_detected": True,
                "gpu_name": name,
                "gpu_utilization_pct": round(util, 1),
                "vram_total_mb": round(total_mb, 1),
                "vram_used_mb": round(used_mb, 1),
                "vram_free_mb": round(free_mb, 1),
                "vram_percent": round(pct, 1),
            }
        except Exception:
            return None

    def detect_cuda_compatible(self) -> bool:
        if self._cuda_cached is not None:
            return self._cuda_cached
        if _HAS_CT2:
            try:
                if ctranslate2.get_cuda_device_count() > 0:
                    self._cuda_cached = True
                    return True
            except Exception:
                pass
        # Fallback check if torch is installed
        try:
            import torch  # type: ignore
            if torch.cuda.is_available():
                self._cuda_cached = True
                return True
        except Exception:
            pass
        self._cuda_cached = False
        return False

    def detect_nvenc_available(self) -> bool:
        if self._nvenc_cached is not None:
            return self._nvenc_cached
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            self._nvenc_cached = False
            return False
        try:
            enc = subprocess.run(
                [ffmpeg, "-hide_banner", "-encoders"],
                capture_output=True,
                text=True,
                timeout=5,
                creationflags=_NO_WINDOW,
            )
            if "h264_nvenc" not in enc.stdout:
                self._nvenc_cached = False
                return False
            # Verify NVENC actually initializes on this driver/GPU with a 1-frame test
            probe = subprocess.run(
                [
                    ffmpeg,
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=black:s=128x128:d=0.1",
                    "-frames:v",
                    "1",
                    "-c:v",
                    "h264_nvenc",
                    "-f",
                    "null",
                    "-",
                ],
                capture_output=True,
                text=True,
                timeout=8,
                creationflags=_NO_WINDOW,
            )
            self._nvenc_cached = probe.returncode == 0
            return self._nvenc_cached
        except Exception:
            self._nvenc_cached = False
            return False

    def get_snapshot(
        self,
        ram_soft_limit: float = 82.0,
        ram_hard_limit: float = 90.0,
        vram_soft_limit: float = 85.0,
        vram_hard_limit: float = 92.0,
    ) -> HardwareSnapshot:
        vm = psutil.virtual_memory()
        ram_total_gb = round(vm.total / (1024 ** 3), 2)
        ram_used_gb = round(vm.used / (1024 ** 3), 2)
        ram_avail_gb = round(vm.available / (1024 ** 3), 2)
        ram_pct = round(vm.percent, 1)

        cpu_name = platform.processor() or platform.machine() or "Unknown CPU"
        cpu_cores = psutil.cpu_count(logical=True) or 1
        cpu_pct = round(psutil.cpu_percent(interval=None), 1)

        gpu = self._query_gpu_nvml() or self._query_gpu_nvidia_smi() or {
            "gpu_detected": False,
            "gpu_name": "None detected (CPU mode)",
            "gpu_utilization_pct": 0.0,
            "vram_total_mb": 0.0,
            "vram_used_mb": 0.0,
            "vram_free_mb": 0.0,
            "vram_percent": 0.0,
        }

        cuda_ok = bool(gpu["gpu_detected"] and self.detect_cuda_compatible())
        nvenc_ok = bool(gpu["gpu_detected"] and self.detect_nvenc_available())

        # Determine recommended device, compute_type, and model tier
        vram_total_mb = gpu["vram_total_mb"]
        vram_free_mb = gpu["vram_free_mb"]

        if cuda_ok and vram_total_mb >= 1800:
            rec_device = "cuda"
            # Use int8_float16 when VRAM is limited (< 6GB) or free VRAM < 3GB
            if vram_total_mb < 6000 or vram_free_mb < 3000:
                rec_compute = "int8_float16"
            else:
                rec_compute = "float16"

            if vram_free_mb >= 2000 and ram_avail_gb >= 1.8:
                rec_model = "small"
            elif vram_free_mb >= 1100 and ram_avail_gb >= 1.2:
                rec_model = "base"
            else:
                rec_model = "tiny"
        else:
            rec_device = "cpu"
            rec_compute = "int8"
            # Prefer 'base' over heavy 'small' on CPU so Whisper stays fast & responsive
            if ram_avail_gb >= 1.5:
                rec_model = "base"
            else:
                rec_model = "tiny"

        # Pressure level
        vram_pct = gpu["vram_percent"] if gpu["gpu_detected"] else 0.0
        if ram_pct >= ram_hard_limit or (cuda_ok and vram_pct >= vram_hard_limit):
            pressure = "critical"
        elif ram_pct >= ram_soft_limit or (cuda_ok and vram_pct >= vram_soft_limit):
            pressure = "elevated"
        else:
            pressure = "ok"

        return HardwareSnapshot(
            cpu_name=cpu_name,
            cpu_cores=cpu_cores,
            cpu_percent=cpu_pct,
            ram_total_gb=ram_total_gb,
            ram_used_gb=ram_used_gb,
            ram_available_gb=ram_avail_gb,
            ram_percent=ram_pct,
            gpu_detected=gpu["gpu_detected"],
            gpu_name=gpu["gpu_name"],
            gpu_utilization_pct=gpu["gpu_utilization_pct"],
            vram_total_mb=gpu["vram_total_mb"],
            vram_used_mb=gpu["vram_used_mb"],
            vram_free_mb=gpu["vram_free_mb"],
            vram_percent=gpu["vram_percent"],
            cuda_compatible=cuda_ok,
            nvenc_available=nvenc_ok,
            recommended_device=rec_device,
            recommended_compute_type=rec_compute,
            recommended_model=rec_model,
            pressure_level=pressure,
        )

    def can_run_whisperx(self) -> tuple[bool, str]:
        snap = self.get_snapshot()
        if snap.pressure_level != "ok":
            return False, f"Memory pressure is {snap.pressure_level}"
        if snap.ram_available_gb < 2.2:
            return False, f"Low free RAM ({snap.ram_available_gb:.2f} GB < 2.2 GB)"
        if snap.cuda_compatible and snap.vram_free_mb < 1800:
            return False, f"Low free VRAM ({snap.vram_free_mb:.0f} MB < 1800 MB)"
        return True, "Sufficient memory available"

    @staticmethod
    def release_memory() -> None:
        """Aggressively free unused Python, CTranslate2/glibc, and CUDA memory between jobs."""
        gc.collect()
        try:
            import torch  # type: ignore
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
                torch.cuda.ipc_collect()
        except Exception:
            pass
        if os.name == "posix":
            try:
                libc = ctypes.CDLL("libc.so.6")
                libc.malloc_trim(0)
            except Exception:
                pass

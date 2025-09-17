#!/usr/bin/env bash
set -euo pipefail

# ===================== 基本路径 =====================
PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_DIR="${PROJECT_ROOT}/env"
WHEEL_DIR="${PROJECT_ROOT}/lib/wheels"

# 注意：PY 会在 ensure_env() 里被设置为 venv 内的 python
PY=""

# ===================== 用法说明 =====================
usage() {
  cat <<'EOF'
Usage:
  # 预处理切片（四叉树 + 紧致裁剪）
  ./run.sh split -i <input_png> -o <out_dir> \
      [--min_size N] [--fill_threshold F] [--black_threshold T] \
      [--always_split] [--trim_gain_split G]

  # 运行时组合校验（左下角为原点），输出 0xRRGGBBAA 序列；可保存 PNG 对照
  ./run.sh check -i <index_dir|index.json> -p x,y -s w,h [--save_png out.png]

  # 连续帧 Demo（视口滑动，含淡入），可导出 gif 与指标
  ./run.sh demo  -i <index_dir|index.json> -s w,h [-n N] \
      [--cache_max_mb MB] [--fade_frames K] [--gif] [--out_dir DIR]

  # 兼容别名：PDF 中将 check 写成 run 的情况
  ./run.sh run   -i <index_dir|index.json> -p x,y -s w,h [--save_png out.png]

  # 性能评测（自动生成 CSV 与 PNG 图表）
  ./run.sh bench from_png   -i <map.png>              -o <bench_out> [参数同 split/demo]
  ./run.sh bench from_index -i <index_dir|index.json> -o <bench_out> [参数同 demo]

说明：
- 所有命令通过本地虚拟环境 env/ 执行；依赖优先从 lib/wheels/*.whl 离线安装，
  若未找到 wheels 且 OFFLINE_ONLY=1，则报错退出；否则回落在线 pip 安装。
- 如评测机完全离线：请提前把 Pillow/NumPy 的 manylinux whl 放到 lib/wheels 下，
  或者在一台可联网机器上执行：pip3 download -d lib/wheels "Pillow==8.4.0" "numpy==1.19.5"
EOF
}

# ===================== 工具函数 =====================
find_sys_python() {
  # 依次尝试常见路径（CentOS7 上可能是 rh-python36/38）
  for c in \
    /usr/bin/python3 \
    /usr/bin/python3.8 \
    /usr/bin/python3.7 \
    /usr/bin/python3.6 \
    /opt/rh/rh-python38/root/usr/bin/python3 \
    /opt/rh/rh-python36/root/usr/bin/python3
  do
    [[ -x "$c" ]] && { echo "$c"; return 0; }
  done
  return 1
}

find_venv_python() {
  for c in "${ENV_DIR}/bin/python3" "${ENV_DIR}/bin/python"; do
    [[ -x "$c" ]] && { echo "$c"; return 0; }
  done
  return 1
}

# ===================== 准备虚拟环境与依赖 =====================
ensure_env() {
  # 复用已存在的 venv
  if [[ -z "${PY}" ]]; then
    if PY="$(find_venv_python)"; then
      return
    fi
  else
    [[ -x "${PY}" ]] && return
  fi

  echo "[env] 创建/准备虚拟环境到 ${ENV_DIR}"

  # 选择系统 python3
  SYS_PY="$(find_sys_python || true)"
  if [[ -z "${SYS_PY}" ]]; then
    echo "[ERROR] 系统未发现可用的 python3。请先在容器内安装其一："
    echo "  yum -y install epel-release && yum -y install python36 python36-pip"
    echo "  # 或：yum -y install centos-release-scl && yum -y install rh-python38 rh-python38-python-pip"
    exit 2
  fi

  # 创建 venv
  "${SYS_PY}" -m venv "${ENV_DIR}"

  # venv 中的 python
  if ! PY="$(find_venv_python)"; then
    echo "[ERROR] 虚拟环境创建失败：${ENV_DIR} 下未找到 python"; exit 2
  fi

  echo "[env] 升级 pip / wheel"
  "${PY}" -m pip install -q --upgrade pip wheel

  # 优先离线安装
  PIP_OPTS=()
  if compgen -G "${WHEEL_DIR}/*.whl" >/dev/null 2>&1; then
    echo "[deps] 使用本地 wheels: ${WHEEL_DIR}"
    PIP_OPTS+=(--no-index --find-links "${WHEEL_DIR}")
  else
    if [[ "${OFFLINE_ONLY:-0}" == "1" ]]; then
      echo "[ERROR] OFFLINE_ONLY=1 且未发现 ${WHEEL_DIR}/*.whl，无法安装依赖。"; exit 3
    fi
    echo "[deps] 未发现本地 wheels，尝试在线安装（需联网）"
  fi

  # 你的程序依赖
  "${PY}" -m pip install -q "${PIP_OPTS[@]}" numpy Pillow
}

# ===================== 子命令实现 =====================
cmd_split() { ensure_env; exec "${PY}" "${PROJECT_ROOT}/bin/splitter.py" "$@"; }
cmd_check() { ensure_env; exec "${PY}" "${PROJECT_ROOT}/bin/runtime_check.py" "$@"; }
cmd_demo()  { ensure_env; exec "${PY}" "${PROJECT_ROOT}/bin/runtime_demo.py" "$@"; }
cmd_bench() { ensure_env; exec "${PY}" "${PROJECT_ROOT}/bin/bench.py" "$@"; }

# ===================== 入口分发 =====================
subcmd="${1:-}"
if [[ -z "${subcmd}" ]]; then usage; exit 1; fi
shift

case "${subcmd}" in
  split) cmd_split "$@";;
  check) cmd_check "$@";;
  run)   echo "[compat] 'run' 子命令已映射为 'check'"; cmd_check "$@";;
  demo)  cmd_demo "$@";;
  bench) cmd_bench "$@";;
  -h|--help|help) usage;;
  *) echo "未知子命令: ${subcmd}"; usage; exit 1;;
esac

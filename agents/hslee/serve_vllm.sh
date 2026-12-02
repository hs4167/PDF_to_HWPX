#!/usr/bin/env bash
# 학교 GPU 서버(code-server)에서 에이전트용 모델을 vLLM으로 띄운다. 서버에 이 파일을 복사해 tmux 안에서 실행:
#     tmux new -s vllm
#     VLLM_API_KEY=비밀키 bash serve_vllm.sh
# 이 PC(WSL)는 code-server 프록시(https://<터널>/proxy/8000/v1)로 부름. 쿠키·키는 저장소 .env의
# UOS_SESSION_API_KEY(code-server-session=…), UOS_VLLM_API_KEY, 주소는 agents/hslee/pi/models.json (provider uos)
#
# 확인한 것 (2026-12-01)
#   - 서버 nvcc 12.4 vs torch cu130 → 실행 중 커널 빌드(ninja) 실패. conda cu13 환경의 CUDA 13 툴킷을 씀
#   - CUDA 13으로 빌드한 모듈이 GLIBCXX_3.4.32 요구 (Ubuntu 22.04 시스템은 3.4.30까지) → conda libstdc++를 LD_PRELOAD
#   - Qwen3.8은 도구 호출을 XML(<tool_call><function=…>)로 씀 → --tool-call-parser qwen3_coder (hermes는 못 읽음)
set -euo pipefail

: "${VLLM_API_KEY:?VLLM_API_KEY를 지정하세요 (이 PC .env의 UOS_VLLM_API_KEY와 같게)}"
MODEL="${MODEL:-Qwen/Qwen3.8-27B}"
NAME="${NAME:-qwen3.8-27b}"
MAX_LEN="${MAX_LEN:-131072}"
TP="${TP:-2}"
PORT="${PORT:-8000}"

source ~/vllm/bin/activate
export HF_HOME="${HF_HOME:-$HOME/hf_cache}"

CU13="$(conda info --base)/envs/cu13"
export CUDA_HOME="$CU13"
export PATH="$CU13/bin:$PATH"
export LD_LIBRARY_PATH="$CU13/lib:${LD_LIBRARY_PATH:-}"
export LD_PRELOAD="$CU13/lib/libstdc++.so.6"

nvcc --version | tail -2
python -c "import torch; print('libstdc++:', [l.split()[-1] for l in open('/proc/self/maps') if 'libstdc++' in l][0])"

exec vllm serve "$MODEL" \
    --served-model-name "$NAME" \
    --tensor-parallel-size "$TP" \
    --port "$PORT" \
    --max-model-len "$MAX_LEN" \
    --gpu-memory-utilization 0.90 \
    --limit-mm-per-prompt '{"image": 8}' \
    --enable-auto-tool-choice --tool-call-parser qwen3_coder \
    --reasoning-parser qwen3 \
    --api-key "$VLLM_API_KEY"

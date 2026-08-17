#!/usr/bin/env bash
# End-to-end demo + idempotency proof. Safe to run repeatedly.
set -euo pipefail
cd "$(dirname "$0")"

echo "############################################################"
echo "# 1. Generate demo source video + transcript + clip requests"
echo "############################################################"
python3 generate_demo_source.py

echo
echo "############################################################"
echo "# 2. Run the agent (RUN A, fresh output dir)"
echo "############################################################"
rm -rf demo/runA
python3 agent/agent.py --video demo/source_video.mp4 --transcript demo/transcript.json \
  --requests demo/clip_requests.json --out demo/runA

echo
echo "############################################################"
echo "# 3. Run the agent again from scratch (RUN B, separate dir)"
echo "############################################################"
rm -rf demo/runB
python3 agent/agent.py --video demo/source_video.mp4 --transcript demo/transcript.json \
  --requests demo/clip_requests.json --out demo/runB

echo
echo "############################################################"
echo "# 4. Verify RUN A and RUN B are byte-for-byte identical"
echo "############################################################"
python3 verify.py demo/runA demo/runB

echo
echo "############################################################"
echo "# 5. Re-run RUN A in place -> must be a pure no-op (all skipped)"
echo "############################################################"
python3 agent/agent.py --video demo/source_video.mp4 --transcript demo/transcript.json \
  --requests demo/clip_requests.json --out demo/runA

echo
echo "############################################################"
echo "# 6. Corrupt RUN A's output, then recover"
echo "############################################################"
rm -rf demo/runC
cp -r demo/runA demo/runC
FIRST_CLIP=$(ls demo/runC/clips/*.mp4 | head -1)
SECOND_CLIP=$(ls demo/runC/clips/*.mp4 | sed -n 2p)
echo "  truncating: $FIRST_CLIP"
python3 -c "open('$FIRST_CLIP','r+b').truncate(100)"
echo "  deleting:   $SECOND_CLIP"
rm "$SECOND_CLIP"
python3 agent/agent.py --video demo/source_video.mp4 --transcript demo/transcript.json \
  --requests demo/clip_requests.json --out demo/runC
python3 verify.py demo/runA demo/runC

echo
echo "############################################################"
echo "# ALL CHECKS PASSED"
echo "############################################################"
rm -rf demo/runB demo/runC
echo "Final demo output is in demo/runA/ (clips/, manifest.json, state/ledger.json)"

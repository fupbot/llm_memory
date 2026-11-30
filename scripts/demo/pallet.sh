#!/usr/bin/env bash
# Put the pallet in aisle A of the Gazebo warehouse, or take it away.
#   pallet.sh add | remove
# (Isaac Sim: run isaac/place_pallet.py in Isaac's Script Editor instead.)
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

case "${1:-}" in
  add)
    gz_call remove gz.msgs.Entity "name: \"pallet\" type: MODEL" >/dev/null 2>&1 || true
    ros2 run ros_gz_sim create -world "$GZ_WORLD" -file "$(pallet_sdf)" -name pallet \
      -x "$PALLET_X" -y "$PALLET_Y" -z 0.0
    echo "Pallet placed in aisle A at ($PALLET_X, $PALLET_Y)."
    ;;
  remove)
    gz_call remove gz.msgs.Entity "name: \"pallet\" type: MODEL"
    echo "Pallet removed."
    ;;
  *)
    echo "usage: $0 add|remove" >&2; exit 2 ;;
esac

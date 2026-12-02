"""Check the AI's authoring policy against the real images (3.7).

The authoring policy (data/ai/authoring-policy.json) tells the AI which commands the target and each
approved tool image have and don't have. This starts a throwaway container from each image, with no
network and a read-only file system, asks it for each command the policy lists, and reports any the
policy gets wrong. Each tool image must also have timeout, which a step's time limit needs (2.6.3).
Run it after the target's Dockerfile changes or a tool image is added to the policy. It never
downloads an image: pull a new tool image first (docker pull <image>).

Usage, from the ``backend/`` directory:

    uv run python scripts/check_authoring_policy.py

Exit codes: 0 when the policy matches every image, 1 when it doesn't, and 2 when an image isn't on
this computer or Docker can't be reached.
"""

from __future__ import annotations

import shlex
import subprocess
import sys

from ocmer.config import settings
from ocmer.services.scenario_generation import load_authoring_policy

# Asked in one container per image: "has <command>" or "lacks <command>" for each.
ASK = 'for c in "$@"; do if command -v "$c" >/dev/null 2>&1; then echo "has $c"; else echo "lacks $c"; fi; done'


def commands_in(image: str, commands: list[str]) -> dict[str, bool]:
    """Which of the commands the image has. Raises RuntimeError when the container can't be started."""
    argv = [
        "docker", "run", "--rm", "--pull", "never", "--network", "none", "--read-only",
        "--entrypoint", "sh", image, "-c", ASK, "check", *commands,
    ]
    result = subprocess.run(argv, capture_output=True, text=True, timeout=60)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or f"docker run exited with {result.returncode}")
    found = {}
    for line in result.stdout.splitlines():
        answer, _, command = line.partition(" ")
        found[command] = answer == "has"
    return found


def check(image: str, commands: list[str], missing: list[str], needs: list[str]) -> list[str]:
    """What the policy says wrongly about one image."""
    found = commands_in(image, sorted({*commands, *missing, *needs}))
    wrong = [f"{image}: the policy lists {command}, which it doesn't have" for command in commands if not found[command]]
    wrong += [f"{image}: the policy says it lacks {command}, which it has" for command in missing if found[command]]
    wrong += [f"{image}: it has no {command}, which steps need" for command in needs if not found[command]]
    return wrong


def main() -> int:
    policy = load_authoring_policy()
    images = [(settings.target_image, policy.target.commands, policy.target.missing_commands, ["timeout", "sh"])]
    images += [(tool.image, tool.commands, tool.missing_commands, ["timeout", "sh"]) for tool in policy.tool_images]
    wrong = []
    for image, commands, missing, needs in images:
        try:
            wrong += check(image, commands, missing, needs)
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as error:
            print(f"error: {image} couldn't be checked: {error}", file=sys.stderr)
            print(f"If it isn't on this computer, pull it first: docker pull {shlex.quote(image)}", file=sys.stderr)
            return 2
        print(f"checked {image}: {len(commands)} commands it has, {len(missing)} it lacks")
    for line in wrong:
        print(line)
    print("The policy matches every image." if not wrong else f"{len(wrong)} problem(s) in the policy.")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())

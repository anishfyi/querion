"""How much longer a test of speed may take: GitHub's shared machines are slower than the computers people use."""
import os

SLOWER = 3 if os.environ.get("CI") else 1

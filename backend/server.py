"""Compatibility entry point for deployments that still use server.py."""

from main import app as app, run

if __name__ == "__main__":
    run()

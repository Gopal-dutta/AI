"""Offline synthetic workflow; never loads or generates a real claim."""
from _global_workflow import run

if __name__ == "__main__":
    run('si_edit')

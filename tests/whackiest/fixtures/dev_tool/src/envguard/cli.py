import argparse


def main() -> int:
    parser = argparse.ArgumentParser(prog="envguard")
    parser.add_subparsers(dest="command")
    return 0

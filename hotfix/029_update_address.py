"""1.39.0: signed updates are published on GitHub, so config.json gets "update.address" (site.address stays the website).
config.json comes with the kit; this adds the one line to an install that still has the older file."""
import os
import re

ADDRESS = "https://raw.githubusercontent.com/polodirects/termux-generator/main/updates"


def run(ctx):
    path = os.path.join(ctx.home, "config.json")
    with open(path, encoding="utf-8") as f:
        text = f.read()
    if '"update.address"' in text:
        return
    new = re.sub(r'(\n([ \t]*)"site\.address"\s*:\s*"[^"]*",)', lambda m: m.group(1) + '\n' + m.group(2) + '"update.address": "%s",' % ADDRESS, text, count=1)
    if new == text:
        ctx.log("update.address was not added: the site.address line was not found")
        return
    ctx.write(path, new)
    ctx.log("update.address added to config.json")

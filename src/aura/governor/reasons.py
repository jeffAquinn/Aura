"""Why each flag stops a skill or an agent, and what makes it usable (T7c, the user, 2026-12-16): the user
should know exactly what is wrong and what to do about it. Fixed text, chosen by rule: no model writes it.
"""

from __future__ import annotations

import re

# (check, what the message says, why it can't be used, how to make it usable). The first match is used.
_RULES: tuple[tuple[str, str, str, str], ...] = (
    ("quarantine", r"program\b(?!.*can be run)", "A compiled program can't be read here, so nobody can tell whether it is harmless.",
     "Remove the file. If the skill needs what it does, have it written in Python, or use a published package that the audit can check."),
    ("quarantine", r"archive|PDF", "What is packed inside can't be checked here, and it could hold a program.",
     "Remove it, and add the files you need from it as plain text."),
    ("quarantine", r"folder that can't be read", "What is inside was never checked, so nobody knows what it holds.",
     "Give yourself permission to read the folder in Finder (Get Info), or remove it."),
    ("quarantine", r"too long to follow", "It is so long that the check stopped before its end, and you wouldn't see what stands there, but an AI would read it.",
     "Shorten it, or write what it says as ordinary text. Making a clean copy shows it as text for you."),
    ("quarantine", r"kind of file", "Skills and agents are made of Python, TOML, Markdown and plain data. Other kinds can run something or hide it.",
     "Remove the file, or save its content as .py, .md, .txt, .json or .csv."),
    ("quarantine", r"readable text", "It isn't plain text, so its content can't be checked.", "Save it again as UTF-8 text, or remove it."),
    ("quarantine", r"link's title", "A link's title appears only when you point at it, so you may never see it, but an AI always reads it.",
     "Delete the title, or write what it says as ordinary text. Making a clean copy shows it as text for you."),
    ("quarantine", r"has HTML", "HTML in a Markdown file can hide words from you that an AI still reads.",
     "Delete the tag and keep its words as ordinary text. Making a clean copy shows it as text for you."),
    ("quarantine", r"characters, written as codes", "The file spells out characters you can't see, so it looks clean while an AI reads a hidden message.",
     "The flag names the character, such as U+200B. In the file it is written as a code, such as \\u200b or \\x1b: find that and delete it. Code that only looks for such a character can keep it in a string of its own."),
    ("quarantine", r"another alphabet", "Its first lines tell Python to decode it differently, so the code that runs isn't the code you see here.",
     "Delete that line, and save the file as UTF-8."),
    ("quarantine", r"hidden characters", "Characters you can't see can carry a secret message to an AI, or make code look different from what it does.",
     "Remove them. Making a clean copy does this for you. Every word stays; line breaks and spaces may become ordinary ones."),
    ("quarantine", r"ordinary space", "It looks like a space but isn't one, so two names or words that look the same can differ.",
     "Replace it with an ordinary space. Making a clean copy does this for you."),
    ("quarantine", r"a name that gives orders", "Aura and the coding agents see the names of files and folders. This one tries to make them ignore you or their rules.",
     "Rename it, and change the code that uses the old name, if any does."),
    ("quarantine", r"orders to an AI", "Aura and the coding agents read this file. Text like this tries to make them ignore you or their rules.",
     "Delete the sentence. An example for a test belongs in the skill's own test_skill.py, which no other file may import."),
    ("quarantine", r"in a comment", "Most programs don't show a comment when they display the file, but an AI still reads it.",
     "Delete the comment, or write what it says as ordinary text. Making a clean copy shows it as text for you."),
    ("quarantine", r"encoded block", "Encoded data can't be read by eye, and it is a common way to carry a program past a check.",
     "Put the decoded content in as plain text or code. If it is an image or a program, leave it out."),
    ("quarantine", r"credential", "A key or token in a file can be used by anyone who reads it, and it would be copied with the skill.",
     "Remove it, and replace the key where it was issued, because it may already be exposed."),
    ("quarantine", r"script", "A script here would be a second program that the Python check never sees.", "Move what it does into skill.py, or remove it."),
    ("quarantine", r"link", "A link can point at your own files elsewhere on the Mac.", "Replace it with a real copy of the file, if the skill needs it."),
    ("quarantine", r"too large", "It is bigger than a whole skill may be, so it wasn't read to the end.", "Shorten it, or keep the data in the Vault and read it from there."),
    ("quarantine", r"can be run", "Nothing in a skill needs to be run by itself.", "Clear the permission. Making a clean copy does this for you."),
    ("quarantine", r"", "It couldn't be checked, and what can't be checked isn't admitted.", "Replace it with an ordinary text file, or remove it."),
    ("static-scan", r"called system", "Something called system is often just the computer's name, and sometimes a way to run commands. A rule can't tell here.",
     "Look at the line shown. Reading a name is fine, and so is running a function the skill defines itself. If it runs one that comes from somewhere else, reject the skill."),
    ("static-scan", r"network", "A skill with network access could fetch code, or send your files and keys to someone. They could leave your Mac without you being asked.",
     "Have Aura fetch the page with her own web tools, which ask you first, and give the result to the skill as an input."),
    ("static-scan", r"runs (?:other programs|system commands|other code)|starts other|opens terminals",
     "It could run anything on the system, outside what this audit can see.", "Do the work in Python, or use a checked package that does it."),
    ("static-scan", r"native code|compiled code", "Compiled code can't be read or checked.", "Use plain Python, or a published package."),
    ("static-scan", r"as code|into code|by name", "The code it would run isn't in the file, so this audit can't see it.",
     "Write the code out directly, and import modules by name at the top of the file."),
    ("static-scan", r"rebuilds objects", "Loading this kind of data can run code hidden inside it.", "Store the data as JSON and read it with the json module."),
    ("static-scan", r"hides wh|another route", "It hides which function is called. Honest code has no need to, so it is treated as an attempt to avoid this check.",
     "Call the function by its plain name, so the audit can judge it."),
    ("static-scan", r"outside the vault", "A skill only sees the Vault, read-only, and /tmp. A path elsewhere won't work, or shows it was written for another machine.",
     "Use a path in the Vault, or /tmp for temporary files."),
    ("static-scan", r"look-alike", "A letter from another alphabet can look the same, so two names that look equal are different.", "Spell the name with ordinary letters."),
    ("static-scan", r"not valid Python", "The file can't be read as Python, so it can't be checked or run.", "Fix the error on the line shown."),
    ("static-scan", r"", "The code does something a skill isn't allowed to do.", "Remove it, or ask a Developer to rewrite that part without it."),
    ("provenance", r"typosquat|one edit", "Its name is almost the same as a popular package's. That is a known trick to get harmful code installed.",
     "Check the spelling, and use the well-known package."),
    ("provenance", r"vulnerabilit", "This version has published security holes.", "Use a version where they are fixed. The advisories listed name it."),
    ("provenance", r"does not exist|is not on PyPI", "The package or version isn't in the public index, so there is nothing to check.", "Correct the name or the version number."),
    ("provenance", r"ready-built|setup code", "Installing it would run its own setup program before any check.", "Use a version with a ready-built package (a wheel), or another package."),
    ("provenance", r"young", "It is new, so few people have looked at it.", "Prefer an established package, or read this one's code before you approve."),
    ("provenance", r"withdrawn", "Its own maintainers took this version back.", "Use the next version."),
    ("provenance", r"", "Where this package comes from couldn't be confirmed, so it counts as unsafe.", "Try again when you're online, or use a package that can be checked."),
    ("tests", r"Aura's own tests", "With this in place, some of Aura's own tests fail, so it could break something she does.",
     "Run the audit again. If the same tests fail, have a Developer look at what they name."),
    ("tests", r"test failed", "A failed test means it doesn't do what it says, or does it wrongly.",
     "Fix the code until the test passes. Change the test only if the test itself is wrong."),
    ("tests", r"", "Its tests couldn't run in the sandbox, so nothing shows that it works or stays inside its limits.", "Fix what the detail names, then audit it again."),
    ("write-scope", r"while it was being audited", "Something wrote to its files after they were read, so part of it was never checked.",
     "Reject this card and audit it again. If it happens again, find out what writes to the Vault's Audit_Staging folder."),
    ("write-scope", r"", "It tries to place files outside its own folder, where they could change something else.", "Move every file into its own folder."),
    ("protected", r"", "It would change Aura's own protected code. Nothing that enters here may.", "Remove those files. A change to Aura herself goes through her source."),
    ("manifest", r"", "The manifest says what it is and what it may do. Without a valid one it can't be judged or limited.", "Correct what the message names in the .toml file."),
    ("version", r"", "The same or a lower version number would hide that the content changed.", "Raise the version number in skill.toml."),
    ("mechanics", r"", "The code does something its approved specification didn't declare.", "Remove that use, or declare it in the specification and approve it again."),
    ("field-notes", r"", "The note can't be added as it is.", "Correct what the message names, then propose it again."),
)


def explain(check: str, message: str) -> tuple[str, str]:
    """(why it can't be used, how to make it usable) for a flag. Empty for a check no rule knows."""
    for rule, says, why, fix in _RULES:
        if rule == check and re.search(says, message):
            return why, fix
    return "", ""

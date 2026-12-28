#!/usr/bin/env python3
"""由 to-heic.sh 生成 Finder 右键操作（.workflow）。用法: python3 mac/build.py"""
import plistlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAME = "转换为 HEIC"
ACTION_ID = "6F0B5C0E-3C1B-4C55-9B0E-0A6C6B7B1D01"

info = {
    "CFBundleIdentifier": "org.frameshift.desktop.heic-quickaction",
    "CFBundleName": NAME,
    "CFBundleShortVersionString": "1.0",
    "NSServices": [{
        "NSBackgroundColorName": "background",
        "NSIconName": "NSActionTemplate",
        "NSMenuItem": {"default": NAME},
        "NSMessage": "runWorkflowAsService",
        "NSRequiredContext": {"NSApplicationIdentifier": "com.apple.finder"},
        "NSSendFileTypes": ["public.image", "public.folder"],
    }],
}

action = {
    "AMAccepts": {"Container": "List", "Optional": True, "Types": ["com.apple.cocoa.string"]},
    "AMActionVersion": "2.0.3",
    "AMApplication": ["Automator"],
    "AMParameterProperties": {k: {} for k in
                              ("COMMAND_STRING", "CheckedForUserDefaultShell", "inputMethod", "shell", "source")},
    "AMProvides": {"Container": "List", "Types": ["com.apple.cocoa.string"]},
    "ActionBundlePath": "/System/Library/Automator/Run Shell Script.action",
    "ActionName": "Run Shell Script",
    "ActionParameters": {
        "COMMAND_STRING": (HERE / "to-heic.sh").read_text(encoding="utf-8"),
        "CheckedForUserDefaultShell": True,
        "inputMethod": 1,  # 选中的项目作为参数传入
        "shell": "/bin/zsh",
        "source": "",
    },
    "BundleIdentifier": "com.apple.RunShellScript",
    "CFBundleVersion": "2.0.3",
    "CanShowSelectedItemsWhenRun": False,
    "CanShowWhenRun": True,
    "Category": ["AMCategoryUtilities"],
    "Class Name": "RunShellScriptAction",
    "InputUUID": "6F0B5C0E-3C1B-4C55-9B0E-0A6C6B7B1D02",
    "OutputUUID": "6F0B5C0E-3C1B-4C55-9B0E-0A6C6B7B1D03",
    "UUID": ACTION_ID,
    "UnlocalizedApplications": ["Automator"],
    "arguments": {},
    "isViewVisible": 1,
}

document = {
    "AMApplicationBuild": "523",
    "AMApplicationVersion": "2.10",
    "AMDocumentVersion": "2",
    "actions": [{"action": action, "isViewVisible": 1}],
    "connectors": {},
    "workflowMetaData": {
        "applicationBundleIDsByPath": {},
        "applicationPaths": [],
        "inputTypeIdentifier": "com.apple.Automator.fileSystemObject",
        "outputTypeIdentifier": "com.apple.Automator.nothing",
        "presentationMode": 15,
        "processesInput": False,
        "serviceApplicationBundleID": "com.apple.finder",
        "serviceInputTypeIdentifier": "com.apple.Automator.fileSystemObject",
        "serviceOutputTypeIdentifier": "com.apple.Automator.nothing",
        "serviceProcessesInput": False,
        "systemImageName": "NSActionTemplate",
        "useAutomaticInputType": False,
        "workflowTypeIdentifier": "com.apple.Automator.servicesMenu",
    },
}

contents = HERE / f"{NAME}.workflow" / "Contents"
contents.mkdir(parents=True, exist_ok=True)
for filename, data in (("Info.plist", info), ("document.wflow", document)):
    with open(contents / filename, "wb") as f:
        plistlib.dump(data, f, sort_keys=False)
print(contents.parent)

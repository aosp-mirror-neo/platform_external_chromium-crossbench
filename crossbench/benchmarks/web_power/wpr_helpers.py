# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import json
import re
import shutil
import tempfile
from typing import TYPE_CHECKING, Final

from crossbench import path as pth
from crossbench.helper.path_finder import WprGoFinder

if TYPE_CHECKING:
  from crossbench.plt.base import Platform

_ENCODING: Final = "utf-8"


class WprBannerDismisser:
  """Configures WebPageReplay to automatically inject cookie banner dismissers.

  Reads embedded metadata from the WPR archive files to discover target banner
  strings, instantiates client-side dismissal scripts, and generates the proxy
  network transformation rules required to inject them.

  It is assumed that the format used is as follows:
   - Any line that does not start with "Dismisser target:" may be ignored.
   - There is at most a single such line.
   - The line, if it exists, is formatted as follows:
        Dismisser target: <type>,<role>,"<text>",<target_url>
     For example:
        Dismisser target: a,button,"Agree",https://www.cnn.com/
   - In the above line, the elements are:
      1. The element type (e.g. "button", "a", "input") is the tag name of the
         element to dismiss.
      2. The element role (e.g. "button", "link", "input") is the ARIA role of
         the element to dismiss.
      3. The element text (e.g. "Accept all cookies", "Decline all cookies") is
         the text content of the element to dismiss.
      4. The target URL (e.g. "https://www.cnn.com") is the URL of the page to
         dismiss the banner on.

    The banner dismisser waits for the page load event and uses a
    MutationObserver to wait for the element to appear on the page and click it.
  """

  @classmethod
  def read_metadata(
    cls, host_platform: Platform, archive_path: pth.LocalPath
  ) -> str:
    httparchive_path = WprGoFinder(host_platform).httparchive()
    return host_platform.sh_stdout(
      httparchive_path, "read-metadata", archive_path
    )

  @classmethod
  def create_rules(cls, metadata: str) -> tuple[str, str] | None:
    match = re.search(
      r"^Dismisser target:\s*([^,]+),([^,]*),\"([^\"]*)\",([^\n]+)",
      metadata,
      re.MULTILINE,
    )
    if not match:
      return None

    elem_type = match.group(1)
    elem_role = match.group(2)
    elem_text = match.group(3)
    target_url = match.group(4)

    js_payload = cls._build_dismisser_script(elem_type, elem_role, elem_text)
    return (js_payload, target_url)

  @classmethod
  def serialize_rules(
    cls,
    js_payload: str,
    target_url: str,
    base_rules_file: pth.LocalPath | None = None,
  ) -> pth.LocalPath:
    """Serializes the banner dismisser rule into a temp directory.

    If `base_rules_file` is provided, its rules and referenced scripts are
    copied into the same directory so all rules apply together.
    """
    tmp_dir: pth.LocalPath = pth.LocalPath(
      tempfile.mkdtemp(prefix="crossbench_wpr_rules_")
    )
    rules: list[dict[str, object]] = []
    if base_rules_file:
      rules.extend(cls._stage_base_rules(base_rules_file, tmp_dir))

    # Only the script's file name goes into the rules file. WPR then looks
    # for the script next to the rules file, which also works on a device.
    with tempfile.NamedTemporaryFile(
      dir=tmp_dir,
      prefix="dismisser_",
      suffix=".js",
      mode="w",
      encoding=_ENCODING,
      delete=False,
    ) as sf:
      sf.write(js_payload)
      script_name: str = pth.LocalPath(sf.name).name
    rules.append({"URLPattern": target_url, "InjectedScript": script_name})

    rules_file: pth.LocalPath = tmp_dir / "rules.json"
    rules_file.write_text(json.dumps(rules, indent=2), encoding=_ENCODING)
    return rules_file

  @classmethod
  def _stage_base_rules(
    cls, base_rules_file: pth.LocalPath, dest_dir: pth.LocalPath
  ) -> list[dict[str, object]]:
    base_dir: pth.LocalPath = base_rules_file.parent.resolve()
    staged: list[dict[str, object]] = []
    copied_scripts: set[str] = set()
    for rule in json.loads(base_rules_file.read_text(encoding=_ENCODING)):
      entry: dict[str, object] = dict(rule)
      staged.append(entry)
      if not (script := entry.get("InjectedScript")):
        continue
      if not isinstance(script, str):
        raise ValueError(
          f"InjectedScript in {base_rules_file} must be a plain filename "
          f"next to the rules file, got: {script!r}"
        )
      src: pth.LocalPath = (base_dir / script).resolve()
      if src.parent != base_dir or src.name != script:
        raise ValueError(
          f"InjectedScript in {base_rules_file} must be a plain filename "
          f"next to the rules file, got: {script!r}"
        )
      if script not in copied_scripts:
        shutil.copyfile(src, dest_dir / script)
        copied_scripts.add(script)
    return staged

  @classmethod
  def _build_dismisser_script(
    cls, elem_type: str, elem_role: str, elem_text: str
  ) -> str:
    template_file = pth.LocalPath(__file__).parent / "dismisser.js"
    mapping = {
      "INJECTED_TYPE": f'"{elem_type}"',
      "INJECTED_ROLE": f'"{elem_role}"',
      "INJECTED_TEXT": f'"{elem_text}"',
    }
    return re.sub(
      r"INJECTED_(TYPE|ROLE|TEXT)",
      lambda m: mapping[m.group(0)],
      template_file.read_text(encoding=_ENCODING),
    )

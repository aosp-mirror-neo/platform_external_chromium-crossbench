# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import json
import tempfile
import urllib.parse
from typing import TYPE_CHECKING, Any, Final, Mapping, Sequence

import pytest

from crossbench import path as pth
from crossbench.action_runner.virtual_device.all import DEFAULT_VIRTUAL_DEVICES
from crossbench.benchmarks.loading.input_source import InputSource
from crossbench.cli.cli import CrossBenchCLI
from crossbench.cli.config.browser import BrowserConfig
from crossbench.plt.macos_input import CtypesMacOSInputApi
from tests import test_helper

if TYPE_CHECKING:
  from crossbench import plt
  from tests.test_helper import TestEnv

CLICK_TEST_PAGE: Final[str] = urllib.parse.quote("""
<!DOCTYPE html>
<html>
<body>
  <button id="button">Click me</button>
  <script>
    const button = document.getElementById('button');

    button.addEventListener('click',
    function() {
      button.id = "clicked-button";
    });
  </script>
</body>
</html>
""")


@pytest.fixture
def browser_config(test_chrome_name: str) -> str:
  return test_chrome_name


@pytest.mark.xdist_group("end2end-benchmark")
class TestDesktopLoading:
  def get_test_platform(self, browser_config: str) -> plt.Platform:
    return BrowserConfig.parse(browser_config).get_platform()

  def supports_native_input(
    self, platform: plt.Platform, input_source: InputSource
  ) -> bool:
    if platform.is_linux or platform.is_android or platform.is_chromeos:
      return True
    if platform.is_win or platform.is_macos:
      return input_source in (
        InputSource.KEYBOARD,
        InputSource.MOUSE,
        InputSource.TOUCH,
      )
    return False

  def focus_text_input_action(
    self, browser_config: str, input_source: InputSource
  ) -> dict[str, object]:
    if input_source != InputSource.KEYBOARD:
      return {
        "action": "js",
        "script": "document.getElementById('input').focus();",
      }
    # Native key events go to the foreground window, which a JS focus() call
    # does not change: click the input first, like the typing CUJs do.
    self.check_input_source_supported(browser_config, InputSource.MOUSE)
    return {
      "action": "click",
      "source": str(InputSource.MOUSE),
      "position": {
        "selector": "textarea[id='input']",
        "required": True,
        "wait": True,
      },
      "verify": "textarea[id='input']:focus",
    }

  def check_input_source_supported(
    self, browser_config: str, input_source: InputSource
  ) -> None:
    if input_source not in DEFAULT_VIRTUAL_DEVICES:
      return
    platform = self.get_test_platform(browser_config)
    if not self.supports_native_input(platform, input_source):
      pytest.skip(
        f"Native input injection ('{input_source}') is not supported on "
        f"{platform}"
      )
    if platform.is_headless:
      pytest.skip(
        f"Native input injection ('{input_source}') requires a display on "
        f"{platform}"
      )
    if (
      platform.is_macos
      and platform.is_local
      and not CtypesMacOSInputApi().is_accessibility_trusted()
    ):
      # The CI bots don't grant the Accessibility permission.
      pytest.skip(
        f"Native input injection ('{input_source}') requires the macOS "
        "Accessibility permission"
      )

  def run_loading_test(
    self,
    browser_config: str,
    page_config: Mapping[str, object],
    test_env: TestEnv,
    probe_config: Mapping[str, object] | None = None,
    extra_args: Sequence[str] = (),
  ) -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
      tmp_path = pth.LocalPath(tmp_dir)
      page_config_file = tmp_path / "page.config.json"
      page_config_file.write_text(json.dumps(page_config), encoding="utf-8")

      cli = CrossBenchCLI()

      args = [
        "loading",
        f"--browser={browser_config}",
        f"--page-config={page_config_file}",
        f"--out-dir={test_env.results_dir}",
        "--env-validation=skip",
        "--throw",
        *list(test_env.cq_flags),
        *extra_args,
      ]
      if probe_config is not None:
        probe_config_file = tmp_path / "probe.config.json"
        probe_config_file.write_text(json.dumps(probe_config), encoding="utf-8")
        args.append(f"--probe-config={probe_config_file}")
      platform = self.get_test_platform(browser_config)
      if platform.is_headless:
        args.append("--headless")

      try:
        cli.run(args)
      except NotImplementedError as e:
        if "uinput injection is only supported on Android SDK" in str(e):
          pytest.skip(f"Skipping test on unsupported Android SDK: {e}")
        raise

  def assert_run_succeeded(self, test_env: TestEnv) -> dict[str, Any]:
    result_files = list(test_env.results_dir.glob("cb.results.json"))
    assert len(result_files) == 1
    with result_files[0].open(encoding="utf-8") as f:
      result = json.load(f)
    assert result["success"], f"Run failed with errors: {result.get('errors')}"
    assert not result["errors"]
    return result

  @pytest.mark.parametrize(
    "input_source",
    [
      InputSource.JS,
      InputSource.TOUCH,
      InputSource.MOUSE,
      InputSource.DRIVER,
    ],
  )
  def test_click(
    self, browser_config: str, input_source: InputSource, test_env: TestEnv
  ) -> None:
    self.check_input_source_supported(browser_config, input_source)
    page_config = {
      "pages": {
        "ClickTest": {
          "actions": [
            {
              "action": "get",
              "url": f"data:text/html;charset=utf-8,{CLICK_TEST_PAGE}",
              "ready_state": "complete",
            },
            {
              "action": "click",
              "position": {
                "selector": "button[id='button']",
                "required": True,
                "scroll_into_view": True,
                "wait": True,
              },
              "verify": "button[id='clicked-button']",
              "source": str(input_source),
            },
          ],
        },
      },
    }

    self.run_loading_test(browser_config, page_config, test_env)

  @pytest.mark.parametrize(
    "input_source", [InputSource.KEYBOARD, InputSource.JS]
  )
  def test_keyboard(
    self, browser_config: str, input_source: InputSource, test_env: TestEnv
  ) -> None:
    self.check_input_source_supported(browser_config, input_source)
    test_text = "abcd"
    expected_text_json = json.dumps(test_text)

    test_page = urllib.parse.quote(f"""
<!DOCTYPE html>
<html>
<body>
  <textarea id="input"
    autofocus
    autocomplete="off"
    autocorrect="off"
    autocapitalize="off"
    spellcheck="false"></textarea>
  <script>
    const input = document.getElementById('input');
    const inputTimestamps = [];

    input.addEventListener('input', function() {{
      inputTimestamps.push(performance.now());
    }});

    function check() {{
      if (input.value !== {expected_text_json}) {{
        return;
      }}

      // Verify timing for KEYBOARD input source.
      // JS input sets the value in a single operation without delays.
      if (inputTimestamps.length > 1) {{
        const totalDuration =
            inputTimestamps[inputTimestamps.length - 1] - inputTimestamps[0];
        // For 4 characters over 2s duration, each character delay is ~500ms.
        // Total elapsed time between 1st and 4th character input events
        // should be ~1500ms (acceptable range: 500ms to 4000ms).
        if (totalDuration < 500 || totalDuration > 4000) {{
          console.error('Total typing duration out of bounds:', totalDuration);
          return;
        }}

        // Each individual character delay should be ~500ms (range: 100-1500ms).
        for (let i = 1; i < inputTimestamps.length; i++) {{
          const delta = inputTimestamps[i] - inputTimestamps[i - 1];
          if (delta < 100 || delta > 1500) {{
            console.error('Interval out of bounds:', i, delta);
            return;
          }}
        }}
      }}

      input.id = 'typed-input';
    }}

    input.addEventListener('input', check);
    input.addEventListener('change', check);
    input.addEventListener('keyup', check);
    setInterval(check, 100);
  </script>
</body>
</html>
""")

    focus_action = self.focus_text_input_action(browser_config, input_source)
    page_config = {
      "pages": {
        "KeyboardTest": {
          "actions": [
            {
              "action": "get",
              "url": f"data:text/html;charset=utf-8,{test_page}",
              "ready_state": "complete",
            },
            focus_action,
            {
              "action": "wait",
              "duration": "1s",
            },
            {
              "action": "text_input",
              "text": test_text,
              "duration": "2s",
              "source": str(input_source),
            },
            {
              "action": "wait_for_element",
              "selector": "textarea[id='typed-input']",
              "timeout": "15s",
            },
          ],
        },
      },
    }

    self.run_loading_test(browser_config, page_config, test_env)

  def test_modifier_key(self, browser_config: str, test_env: TestEnv) -> None:
    self.check_input_source_supported(browser_config, InputSource.KEYBOARD)
    test_page = urllib.parse.quote("""
<!DOCTYPE html>
<html>
<body>
  <textarea id="input"></textarea>
  <script>
    const seen = new Set();
    function record(e) {
      if (e.code !== 'ShiftLeft') return;
      seen.add(e.type);
      if (seen.has('keydown') && seen.has('keyup')) {
        document.body.id = 'modifier-seen';
      }
    }
    window.addEventListener('keydown', record);
    window.addEventListener('keyup', record);
  </script>
</body>
</html>
""")
    page_config = {
      "pages": {
        "ModifierKeyTest": {
          "actions": [
            {
              "action": "get",
              "url": f"data:text/html;charset=utf-8,{test_page}",
              "ready_state": "complete",
            },
            self.focus_text_input_action(browser_config, InputSource.KEYBOARD),
            {
              "action": "raw_input",
              "source": str(InputSource.KEYBOARD),
              "events": [
                {"event": "key", "key_code": "ShiftLeft", "is_down": True},
                {"event": "wait", "duration": "100ms"},
                {"event": "key", "key_code": "ShiftLeft", "is_down": False},
              ],
            },
            {
              "action": "wait_for_element",
              "selector": "body[id='modifier-seen']",
              "timeout": "5s",
            },
          ],
        },
      },
    }

    self.run_loading_test(browser_config, page_config, test_env)

  @pytest.mark.parametrize("input_source", [InputSource.TOUCH, InputSource.JS])
  def test_scroll(
    self, browser_config: str, input_source: InputSource, test_env: TestEnv
  ) -> None:
    self.check_input_source_supported(browser_config, input_source)
    test_page = urllib.parse.quote("""
<!DOCTYPE html>
<html>
<head>
  <title>Scroll Test</title>
  <style>
    #scrollable-area {
      height: 200px;
      overflow-y: auto;
    }
    #content {
      height: 500px;
    }
  </style>
</head>
<body>
  <div id="no-scroll"></div>
  <div id="scrollable-area">
    <div id="content">
    </div>
  </div>
  <script>
    const scrollableArea = document.getElementById('scrollable-area');
    scrollableArea.addEventListener('scroll', function() {
      document.getElementById('no-scroll').id = 'yes-scroll';
    });
  </script>
</body>
</html>
""")

    page_config = {
      "pages": {
        "ScrollTest": {
          "actions": [
            {
              "action": "get",
              "url": f"data:text/html;charset=utf-8,{test_page}",
              "ready_state": "complete",
            },
            {
              "action": "wait_for_element",
              "selector": "div[id='scrollable-area']",
              "timeout": "10s",
            },
            {
              "action": "scroll",
              "selector": "div[id='scrollable-area']",
              "required": True,
              "source": str(input_source),
              "distance": 50,
            },
            {
              "action": "wait_for_element",
              "selector": "div[id='yes-scroll']",
              "timeout": "1s",
            },
            {
              "action": "wait_for_condition",
              "condition": "return !!document.getElementById('yes-scroll')",
              "timeout": "1s",
            },
          ],
        },
      },
    }

    self.run_loading_test(browser_config, page_config, test_env)

  def test_wait_for_element_before_document_has_root_element(
    self, browser_config: str, test_env: TestEnv
  ) -> None:
    test_page = urllib.parse.quote("""
<!DOCTYPE html>
<html>
<body>
  <div id="target">Target</div>
</body>
</html>
""")
    # Makes the page look like a window that spans the whole display, as on
    # Android 15 and later, so that select_element.js would measure the bottom
    # inset. Removes the root element until wait_for_element's first poll runs,
    # then re-attaches it asynchronously so that poll observes a rootless
    # document (matching a document that has just started loading).
    remove_root_element_js = """
      Object.defineProperty(window, 'screenY', {value: 0});
      Object.defineProperty(
          window, 'outerHeight', {get: () => screen.height});
      const root = document.documentElement;
      root.remove();
      const origQuerySelectorAll = document.querySelectorAll.bind(document);
      document.querySelectorAll = function(...args) {
        if (!document.documentElement) {
          document.querySelectorAll = origQuerySelectorAll;
          setTimeout(() => document.appendChild(root), 0);
        }
        return origQuerySelectorAll(...args);
      };
    """

    page_config = {
      "pages": {
        "RootElementTest": {
          "actions": [
            {
              "action": "get",
              "url": f"data:text/html;charset=utf-8,{test_page}",
              "ready_state": "complete",
            },
            {"action": "js", "script": remove_root_element_js},
            # Waiting has to carry on until the root element is back. It
            # used to fail on its first look, in a script that expected one.
            {
              "action": "wait_for_element",
              "selector": "div[id='target']",
              "timeout": "10s",
            },
          ],
        },
      },
    }

    self.run_loading_test(browser_config, page_config, test_env)
    self.assert_run_succeeded(test_env)

  def test_mouse_move(self, browser_config: str, test_env: TestEnv) -> None:
    self.check_input_source_supported(browser_config, InputSource.MOUSE)
    test_page = urllib.parse.quote("""
<!DOCTYPE html>
<html>
<body style="margin: 0; width: 100vw; height: 100vh;">
  <script>
    // Track the top-left-most point seen rather than the first event: the
    // browser can report the cursor's previous position on page load, which
    // may lie anywhere relative to the injected path.
    let minPoint = null;
    window.addEventListener('mousemove', (e) => {
      if (!minPoint) {
        minPoint = { x: e.clientX, y: e.clientY };
        return;
      }
      minPoint.x = Math.min(minPoint.x, e.clientX);
      minPoint.y = Math.min(minPoint.y, e.clientY);
      if (e.clientX > minPoint.x + 50 && e.clientY > minPoint.y + 50) {
        document.body.id = 'mouse-moved';
      }
    });
  </script>
</body>
</html>
""")
    page_config = {
      "pages": {
        "MouseMoveTest": {
          "actions": [
            {
              "action": "get",
              "url": f"data:text/html;charset=utf-8,{test_page}",
              "ready_state": "complete",
            },
            {
              "action": "mouse_move",
              "waypoints": [
                {
                  "x": 150,
                  "y": 400,
                },
                {
                  "x": 350,
                  "y": 400,
                },
                {
                  "x": 350,
                  "y": 600,
                },
              ],
              "duration": "300ms",
            },
            {
              "action": "wait_for_element",
              "selector": "body[id='mouse-moved']",
              "timeout": "5s",
            },
          ],
        },
      },
    }

    self.run_loading_test(browser_config, page_config, test_env)

  def test_loading_without_open_browser(
    self, browser_config: str, test_env: TestEnv
  ) -> None:
    page_config = {
      "pages": {
        "NoBrowserTest": {
          "actions": [
            {
              "action": "wait",
              "duration": "0.5s",
            }
          ],
        },
      },
    }

    self.run_loading_test(
      browser_config,
      page_config,
      test_env,
      extra_args=["--start-browser=false", "--no-splash"],
    )
    self.assert_run_succeeded(test_env)

  def test_loading_begins_without_open_browser(
    self, browser_config: str, test_env: TestEnv
  ) -> None:
    test_page = urllib.parse.quote("""
<!doctype html>
<html>
  <head><title>Delayed Start Test</title></head>
  <body><p>Started mid-story</p></body>
</html>
""")
    page_config = {
      "pages": {
        "DelayedStartTest": {
          "actions": [
            {
              "action": "wait",
              "duration": "0.5s",
            },
            {
              "action": "start_browser",
            },
            {
              "action": "get",
              "url": f"data:text/html;charset=utf-8,{test_page}",
              "ready_state": "complete",
            },
          ],
        },
      },
    }

    self.run_loading_test(
      browser_config,
      page_config,
      test_env,
      extra_args=["--start-browser=false", "--no-splash"],
    )
    self.assert_run_succeeded(test_env)

  def test_loading_open_and_close_browser_multiple_times(
    self, browser_config: str, test_env: TestEnv
  ) -> None:
    test_page_1 = urllib.parse.quote(
      "<!doctype html><html><head><title>Page 1</title></head></html>"
    )
    test_page_2 = urllib.parse.quote(
      "<!doctype html><html><head><title>Page 2</title></head></html>"
    )
    test_page_3 = urllib.parse.quote(
      "<!doctype html><html><head><title>Page 3</title></head></html>"
    )

    page_config = {
      "pages": {
        "ReopenBrowserTest": {
          "actions": [
            {
              "action": "get",
              "url": f"data:text/html;charset=utf-8,{test_page_1}",
              "ready_state": "complete",
            },
            {
              "action": "stop_browser",
            },
            {
              "action": "wait",
              "duration": "0.5s",
            },
            {
              "action": "start_browser",
            },
            {
              "action": "get",
              "url": f"data:text/html;charset=utf-8,{test_page_2}",
              "ready_state": "complete",
            },
            {
              "action": "stop_browser",
            },
            {
              "action": "wait",
              "duration": "0.5s",
            },
            {
              "action": "start_browser",
            },
            {
              "action": "get",
              "url": f"data:text/html;charset=utf-8,{test_page_3}",
              "ready_state": "complete",
            },
            {
              "action": "js",
              "script": "return document.title;",
            },
          ],
        },
      },
    }

    self.run_loading_test(browser_config, page_config, test_env)
    self.assert_run_succeeded(test_env)

  def test_close_all_tabs(self, browser_config: str, test_env: TestEnv) -> None:
    page_1 = urllib.parse.quote(
      "<!doctype html><html><head><title>Page 1</title></head></html>"
    )
    page_2 = urllib.parse.quote(
      "<!doctype html><html><head><title>Page 2</title></head></html>"
    )
    page_3 = urllib.parse.quote(
      "<!doctype html><html><head><title>Page 3</title></head></html>"
    )
    final_page = urllib.parse.quote(
      "<!doctype html><html><head><title>Final Page</title></head></html>"
    )

    page_config = {
      "pages": {
        "CloseAllTabsTest": {
          "actions": [
            {
              "action": "get",
              "url": f"data:text/html;charset=utf-8,{page_1}",
              "ready_state": "complete",
            },
            {
              "action": "get",
              "url": f"data:text/html;charset=utf-8,{page_2}",
              "target": "_blank",
              "ready_state": "complete",
            },
            {
              "action": "get",
              "url": f"data:text/html;charset=utf-8,{page_3}",
              "target": "_blank",
              "ready_state": "complete",
            },
            {
              "action": "close_all_tabs",
            },
            {
              "action": "wait_for_condition",
              "condition": "return window.location.href === 'about:blank';",
              "timeout": "5s",
            },
            {
              "action": "get",
              "url": f"data:text/html;charset=utf-8,{final_page}",
              "ready_state": "complete",
            },
            {
              "action": "switch_tab",
              "relative_tab_index": 1,
            },
            {
              "action": "wait_for_condition",
              "condition": "return document.title === 'Final Page';",
              "timeout": "5s",
            },
          ],
        },
      },
    }

    self.run_loading_test(browser_config, page_config, test_env)
    self.assert_run_succeeded(test_env)

  def test_session_start_closes_open_tabs(
    self, browser_config: str, test_env: TestEnv
  ) -> None:
    platform = self.get_test_platform(browser_config)
    if not platform.is_local:
      pytest.skip("Local user-data-dir test requires a local browser platform")

    leftover_1 = urllib.parse.quote(
      "<!doctype html><html><head><title>Leftover 1</title></head></html>"
    )
    leftover_2 = urllib.parse.quote(
      "<!doctype html><html><head><title>Leftover 2</title></head></html>"
    )
    story_page = urllib.parse.quote(
      "<!doctype html><html><head><title>Story Page</title></head></html>"
    )

    with tempfile.TemporaryDirectory() as user_data_dir:
      default_profile_dir = pth.LocalPath(user_data_dir) / "Default"
      default_profile_dir.mkdir(parents=True)
      preferences = {
        "session": {
          "restore_on_startup": 4,
          "startup_urls": [
            f"data:text/html;charset=utf-8,{leftover_1}",
            f"data:text/html;charset=utf-8,{leftover_2}",
          ],
        },
      }
      (default_profile_dir / "Preferences").write_text(
        json.dumps(preferences), encoding="utf-8"
      )

      page_config = {
        "pages": {
          "SessionStartClosesOpenTabsTest": {
            "actions": [
              {
                "action": "get",
                "url": f"data:text/html;charset=utf-8,{story_page}",
                "ready_state": "complete",
              },
              {
                "action": "switch_tab",
                "relative_tab_index": 1,
              },
              {
                "action": "wait_for_condition",
                "condition": "return document.title === 'Story Page';",
                "timeout": "5s",
              },
            ],
          },
        },
      }

      self.run_loading_test(
        browser_config,
        page_config,
        test_env,
        extra_args=[
          f"--browser-cache-dir={user_data_dir}",
          "--keep-browser-cache",
        ],
      )
      self.assert_run_succeeded(test_env)


if __name__ == "__main__":
  test_helper.run_pytest(__file__)

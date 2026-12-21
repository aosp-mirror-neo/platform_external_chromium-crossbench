# Copyright 2024 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import datetime as dt
import logging
from typing import TYPE_CHECKING, Final, override

from crossbench.action_runner.action.click import ClickAction
from crossbench.action_runner.action.enums import ReadyState
from crossbench.action_runner.action.text_input import TextInputAction
from crossbench.benchmarks.loading.config.login.base import PresetLoginBlock

if TYPE_CHECKING:
  from crossbench.action_runner.action_runner import ActionRunner
  from crossbench.cli.config.secrets import UsernamePassword
  from crossbench.runner.actions import Actions

GOOGLE_LOGIN_URL: Final[str] = (
  "https://accounts.google.com/Logout?"
  "continue=https%3A%2F%2Faccounts.google.com%2Fv3%2Fsignin%2Fidentifier%3F"
  "flowName%3DGlifWebSignIn%26flowEntry%3DServiceLogin"
)

SUCCESSFUL_LOGIN_REDIRECT: Final[str] = "https://myaccount.google.com"

ADD_PASSKEY_REDIRECT: Final[str] = (
  "https://accounts.google.com/v3/signin/speedbump/passkeyenrollment"
)
SKIP_PASSKEY_ACTION: Final[ClickAction] = ClickAction.parse(
  {
    "action": "click",
    "pos": {
      "selector": "xpath///span[contains(text(), 'Not now')]",
      "required": True,
      "wait": True,
    },
    "source": "js",
  }
)

ADD_RECOVERY_PHONE_REDIRECT: Final[str] = (
  "https://gds.google.com/web/recoveryoptions"
)
SKIP_RECOVERY_PHONE: Final[ClickAction] = ClickAction.parse(
  {
    "action": "click",
    "pos": {
      "selector": "[aria-label='Skip'], [aria-label='Cancel']",
      "required": True,
      "wait": True,
    },
    "source": "js",
  }
)

ADD_HOME_ADDRESS_REDIRECT: Final[str] = "https://gds.google.com/web/homeaddress"
SKIP_HOME_ADDRESS: Final[ClickAction] = ClickAction.parse(
  {
    "action": "click",
    "pos": {
      "selector": "[aria-label='Skip']",
      "required": True,
      "wait": True,
    },
    "source": "js",
  }
)

SUSPICIOUS_ACTIVITY_URL: Final[str] = (
  "https://myaccount.google.com/notifications"
)
CHECK_SUSPICIOUS_ACTIVITY: Final[ClickAction] = ClickAction.parse(
  {
    "action": "click",
    "pos": {
      "selector": "[aria-label='Check activity']",
      "required": True,
    },
    "source": "js",
  }
)

CLICK_YES_IT_WAS_ME: Final[ClickAction] = ClickAction.parse(
  {
    "action": "click",
    "pos": {
      "selector": "xpath///button[./span[text()='Yes, it was me']]",
      "required": True,
      "wait": True,
    },
    "source": "js",
    "verify": "xpath///body[not(./button[./span[text()='Yes, it was me']])]",
  }
)

DISMISS_CHROME_SIGNIN: Final[TextInputAction] = TextInputAction.parse(
  {
    "action": "text_input",
    "keyevent": "Escape",
    "source": "keyboard",
  }
)


class GoogleLogin(PresetLoginBlock):
  """Google-specific login steps."""

  def _dismiss_chrome_signin_prompt(
    self, action: Actions, runner: ActionRunner
  ) -> None:
    action.wait(1)
    try:
      runner.text_input(DISMISS_CHROME_SIGNIN)
    except NotImplementedError as e:
      logging.debug("Could not dismiss Chrome sign-in prompt: %s", e)

  def _submit_login_field(
    self,
    action: Actions,
    runner: ActionRunner,
    secret: UsernamePassword,
    aria_label: str,
    input_val: str,
    button_name: str,
  ) -> None:
    if secret.is_interactive:
      return
    action.wait_js_condition(
      (
        "return "
        f"document.querySelector(\"[aria-label='{aria_label}']\") != null &&"
        f"document.getElementById({button_name!r}) != null;"
      ),
      0.2,
      timeout=20,
    )
    self._dismiss_chrome_signin_prompt(action, runner)
    action.js(
      "const inputField ="
      f" document.querySelector(\"[aria-label='{aria_label}']\");"
      f"inputField.value = {input_val!r};"
      f"document.getElementById({button_name!r}).click();"
    )

  def timeout(self, secret: UsernamePassword) -> dt.timedelta:
    if secret.is_interactive:
      return dt.timedelta(seconds=60)
    return dt.timedelta(seconds=20)

  @override
  def run_browser_login(self, runner: ActionRunner) -> None:
    run = runner.run
    secret: UsernamePassword | None = run.secrets.google
    if not secret:
      raise RuntimeError("No google login provided")

    if self.is_logged_in(run, secret, strict=True):
      return

    with run.actions("Login", measure=False) as action:
      logging.info("Logging into Google with account: %s", secret.username)
      action.show_url(
        GOOGLE_LOGIN_URL,
        ready_state=ReadyState.INTERACTIVE,
        timeout=self.timeout(secret),
      )
      self._submit_login_field(
        action,
        runner,
        secret,
        "Email or phone",
        secret.username,
        "identifierNext",
      )
      self._submit_login_field(
        action,
        runner,
        secret,
        "Enter your password",
        secret.password,
        "passwordNext",
      )

      action.wait_js_condition(
        (
          "return !document.URL.startsWith("
          "'https://accounts.google.com/v3/signin/challenge/pwd');"
        ),
        0.2,
        self.timeout(secret),
      )
      action.wait_for_ready_state(ReadyState.COMPLETE, self.timeout(secret))

      wait_range = run.wait_range(0.2, self.timeout(secret))
      for step in wait_range.wait_with_backoff():
        current_url = action.current_url()

        if current_url.startswith(SUCCESSFUL_LOGIN_REDIRECT):
          break

        if current_url.startswith(ADD_PASSKEY_REDIRECT):
          logging.info("Dismissing passkey enrollment page.")
          self._dismiss_login_page(
            action,
            runner,
            SKIP_PASSKEY_ACTION,
            ADD_PASSKEY_REDIRECT,
            step.time_left,
          )

        if current_url.startswith(ADD_RECOVERY_PHONE_REDIRECT):
          logging.info("Dismissing account recovery page.")
          self._dismiss_login_page(
            action,
            runner,
            SKIP_RECOVERY_PHONE,
            ADD_RECOVERY_PHONE_REDIRECT,
            step.time_left,
          )

        if current_url.startswith(ADD_HOME_ADDRESS_REDIRECT):
          logging.info("Dismissing add home address page.")
          self._dismiss_login_page(
            action,
            runner,
            SKIP_HOME_ADDRESS,
            ADD_HOME_ADDRESS_REDIRECT,
            step.time_left,
          )

      self._clear_suspicious_activity(action, runner)

  def _dismiss_login_page(
    self,
    action: Actions,
    runner: ActionRunner,
    click_action: ClickAction,
    current_url: str,
    timeout: dt.timedelta,
  ) -> None:
    runner.click(click_action)
    action.wait_js_condition(
      f"return !document.URL.startsWith('{current_url}');", 0.2, timeout
    )
    action.wait_for_ready_state(ReadyState.COMPLETE, timeout)

  def _clear_suspicious_activity(
    self, action: Actions, runner: ActionRunner
  ) -> None:
    has_suspicious_activity = action.js(
      "return document.querySelector("
      "\"[aria-label='Check activity']\") != null;"
    )

    if not has_suspicious_activity:
      return

    runner.click(CHECK_SUSPICIOUS_ACTIVITY)
    runner.click(CLICK_YES_IT_WAS_ME)

"""Use system Chromium in cloud, or Playwright's installed browser on macOS."""
import os
import json
from pathlib import Path


def choose_option(control, value=None, *, label=None):
    """Exercise the visible select, not its hidden native form-data bridge."""
    control.click()
    menu = control.page.get_by_role('listbox')
    if label is not None:
        option = menu.get_by_role('option', name=label, exact=True)
    else:
        option = menu.locator('[role="option"][data-value=' + json.dumps(str(value)) + ']')
    option.click()


def launch_chromium(playwright):
    executable = os.getenv('CHROMIUM_EXECUTABLE_PATH')
    if not executable and Path('/usr/bin/chromium').is_file():
        executable = '/usr/bin/chromium'
    options = {'executable_path': executable} if executable else {}
    if executable == '/usr/bin/chromium':
        options['args'] = ['--no-sandbox']
    return playwright.chromium.launch(**options)

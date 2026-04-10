from typing import Dict, Optional


class Memory:
    def __init__(self):
        self.last_action: Optional[Dict] = None
        self.repeated_count: int = 0

    def update_last_action(self, action: Dict):
        if action == self.last_action:
            self.repeated_count += 1
        else:
            self.repeated_count = 0
        self.last_action = action

    async def detect_login_success(self, page) -> bool:
        try:
            logout_btn = page.get_by_role("button", name="logout")
            logout_link = page.get_by_role("link", name="logout")
            if await logout_btn.count() > 0 or await logout_link.count() > 0:
                return True

            for label in ["sign out", "my account", "account", "profile"]:
                locator = page.get_by_role("link", name=label)
                if await locator.count() > 0:
                    return True

            if "Products/GetProducts".lower() in page.url.lower():
                return True
        except Exception:
            pass
        return False

    def should_stop(self, max_steps: int, step_index: int) -> bool:
        if max_steps and step_index >= max_steps:
            return True
        if self.repeated_count >= 5:
            return True
        return False

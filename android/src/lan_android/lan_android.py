from flet.core.constrained_control import ConstrainedControl


class LanAndroid(ConstrainedControl):
    def __init__(self, expand=None):
        super().__init__(expand=expand)

    def _get_control_name(self):
        return "lan_android"

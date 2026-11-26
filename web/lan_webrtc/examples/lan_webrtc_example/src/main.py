import flet as ft
from lan_webrtc import LanWebrtc


def main(page: ft.Page):
    page.title = "LAN Chat Web"
    page.theme_mode = ft.ThemeMode.LIGHT
    page.padding = 0
    page.bgcolor = "#F6F8FC"
    page.add(LanWebrtc(expand=True))


ft.app(main)

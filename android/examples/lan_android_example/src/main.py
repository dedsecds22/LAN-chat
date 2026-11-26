import flet as ft
from lan_android import LanAndroid


def main(page: ft.Page):
    page.title = "LAN Chat Android"
    page.theme_mode = ft.ThemeMode.LIGHT
    page.padding = 0
    page.add(LanAndroid(expand=True))


ft.app(main)

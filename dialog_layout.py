"""Shared behaviour for the Football Clips review and export dialogs."""


def layout(dialog, *, spacing=12):
    # GtkDialog binds Escape to its "close" action. Block just that fallback
    # so a cell editor or dropdown can still handle Escape locally. Cancel and
    # the window manager's close button use separate response/delete signals.
    dialog.connect("close", lambda widget: widget.stop_emission_by_name("close"))
    area = dialog.get_content_area()
    area.set_spacing(spacing)
    area.set_border_width(16)
    return area

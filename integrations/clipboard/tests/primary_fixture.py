# SPDX-License-Identifier: GPL-3.0-or-later
"""Take PRIMARY, print its X server time and answer only TIMESTAMP until it is lost."""
from Xlib import X, Xatom, display
from Xlib.protocol import event


def main():
    connection = display.Display()
    timestamp = connection.intern_atom('TIMESTAMP')
    screen = connection.screen()
    window = screen.root.create_window(0, 0, 1, 1, 0, screen.root_depth, X.InputOutput, X.CopyFromParent,
                                       event_mask=X.PropertyChangeMask)
    # A property change reports the current time of the server.
    window.change_property(connection.intern_atom('TEST_CLOCK'), Xatom.INTEGER, 32, [0])
    taken = connection.next_event().time
    window.set_selection_owner(Xatom.PRIMARY, taken)
    if connection.get_selection_owner(Xatom.PRIMARY).id != window.id:
        raise SystemExit('Could not take PRIMARY')
    print(taken, flush=True)
    while True:
        request = connection.next_event()
        if request.type == X.SelectionClear:
            return
        if request.type != X.SelectionRequest:
            continue
        answered = request.target == timestamp
        if answered:
            request.requestor.change_property(request.property, Xatom.INTEGER, 32, [taken])
        request.requestor.send_event(event.SelectionNotify(
            time=request.time, requestor=request.requestor, selection=request.selection,
            target=request.target, property=request.property if answered else X.NONE))
        connection.flush()


if __name__ == '__main__':
    main()

"""CircuitPython on an original Raspberry Pi Pico. One physical press sends one J."""

import time


class PressGate:
    """Start disarmed and require a stable release between taps."""

    def __init__(self):
        self.armed = False
        self.pressed = None
        self.since = 0

    def sample(self, pressed, now):
        if pressed != self.pressed:
            self.pressed = pressed
            self.since = now
        elif not pressed and now - self.since >= 0.075:
            self.armed = True
        elif pressed and self.armed and now - self.since >= 0.025:
            self.armed = False
            return True
        return False


def main():
    import board
    import digitalio
    import usb_hid
    from adafruit_hid.keyboard import Keyboard
    from adafruit_hid.keycode import Keycode

    switch = digitalio.DigitalInOut(board.GP15)
    switch.switch_to_input(pull=digitalio.Pull.UP)
    led = digitalio.DigitalInOut(board.LED)
    led.switch_to_output(value=False)
    keyboard = Keyboard(usb_hid.devices)
    gate = PressGate()
    flash_until = 0
    while True:
        now = time.monotonic()
        if gate.sample(not switch.value, now):
            keyboard.send(Keycode.J)
            flash_until = now + 0.16
        led.value = now < flash_until
        time.sleep(0.005)


if __name__ == "__main__":
    main()

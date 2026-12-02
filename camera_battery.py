from battery_sensor import BatterySensor


class CameraBatterySensor(BatterySensor):
    def __init__(self, pin='PA3', factor=5.0, volt_max=5.0, calibrated=False, curve=None, volt_min=3.0):
        super().__init__(pin, factor, volt_max, volt_min, camera=True, calibrated=calibrated, curve=curve)

import unittest
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from custom_components.raumwaerme.display_readings import display_snapshot, display_reading
from custom_components.raumwaerme.measurements import climate_reading
NOW=1800000000
def state(value, unit, age=0, **attrs):
    return NS(state=str(value),attributes={"unit_of_measurement":unit,**attrs},
        last_reported=datetime.fromtimestamp(NOW-age,timezone.utc),
        last_updated=datetime.fromtimestamp(NOW-age-120,timezone.utc))
class Display(unittest.TestCase):
    def test_available_old_room_humidity_and_trv(self):
        cfg={"indoor":"sensor.room","mold_indoor_humidity":"sensor.rh","climates":["climate.a","climate.b"]}
        states={"sensor.room":state(15.7,"°C",14400),"sensor.rh":state(47,"%",3600),
            "climate.a":state("heat","°C",7200,current_temperature=15.8,temperature=17,hvac_action="idle"),
            "climate.b":state("unavailable","°C",0,current_temperature=17,temperature=17)}
        snap=display_snapshot(cfg,states,NOW,"°C")
        self.assertEqual(snap["room"]["value"],15.7)
        self.assertEqual(snap["room"]["report"],NOW-14400)
        self.assertEqual(snap["humidity"]["value"],47)
        self.assertEqual(snap["thermostats"]["climate.a"]["value"],15.8)
        self.assertIsNone(snap["thermostats"]["climate.b"]["value"])
        self.assertEqual(snap["thermostats"]["climate.b"]["status"],"unavailable")
        precise=climate_reading("climate.a",states["climate.a"],"°C",NOW)
        self.assertIsNone(precise["actual"])
        self.assertFalse(precise["activity_fresh"])
    def test_equal_reports_use_actual_report_and_no_poll_substitution(self):
        s=state(17,"°C",0)
        self.assertEqual(display_reading("sensor.a",s,NOW,"temperature")["report"],NOW)
        self.assertEqual(display_reading("sensor.a",s,NOW+3600,"temperature")["report"],NOW)
    def test_unknown_invalid_and_future(self):
        for x in (state("unknown","°C"),state("unavailable","°C"),None):
            self.assertEqual(display_reading("sensor.a",x,NOW,"temperature")["status"],"unavailable")
        for x in (state("NaN","°C"),state(100,"°C"),state(17,"K")):
            self.assertEqual(display_reading("sensor.a",x,NOW,"temperature")["status"],"invalid")
        self.assertIsNone(display_reading("sensor.a",state(17,"°C",-1),NOW,"temperature")["report"])
        self.assertEqual(display_reading("sensor.a",state(68,"°F"),NOW,"temperature")["value"],20)
        self.assertIsNone(display_reading("sensor.rh",state(101,"%"),NOW,"humidity")["value"])
        self.assertIsNone(display_reading(None,None,NOW,"humidity"))

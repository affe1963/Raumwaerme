"""Read-only simulation boundary for alarm and mold UI integrations.
The real HA adapter must obtain actor identity from authenticated HA context.
No IO, network, entity lookup, service call, or thermostat action here.
"""
from dataclasses import dataclass
from .prevention import Monitor, valid, Incident


@dataclass(frozen=True)
class Reading:
    temperature: float
    humidity: float
    minute: int

    def fresh(self, now, max_age=15, *, outdoor=False):
        return (valid(self.minute, 0, 10**12) and
                0 <= now-self.minute <= max_age and
                valid(self.temperature, -60 if outdoor else 0, 60 if outdoor else 45) and
                valid(self.humidity, 1, 100))


class MoldPreview:
    """Independent monitors scoped by stable (site, area, room) identifiers."""
    def __init__(self):
        self._room = {}
        self._first = {}
        self._last = {}

    def evaluate(self, room, now, indoor, outdoor=None, *, enabled=False,
                 automatic=False, away=False, asleep=False, wall_offset=1,
                 base=17, reserve=1, cap=24, rise=3):
        if not isinstance(room, tuple) or len(room)!=3 or not all(isinstance(x,str) and x for x in room):
            raise ValueError('Standort, Bereich und Raum erforderlich')
        m = self._room.setdefault(room, Monitor())
        def stop(status):
            m.reset(); self._first.pop(room,None); self._last.pop(room,None)
            return {'status':status,'proposal':None,'mode':'simulation'}
        if enabled is not True:
            return stop('disabled')
        if (not valid(now,0,10**12) or not isinstance(indoor,Reading) or
                not indoor.fresh(now) or not isinstance(outdoor,Reading) or
                not outdoor.fresh(now,outdoor=True)):
            return stop('data_missing')
        last=self._last.get(room)
        if last is not None and not 0 <= now-last <= 15:
            stop('data_missing')
        first=self._first.setdefault(room,indoor.minute)
        self._last[room]=now
        result=m.sample(now,indoor.temperature,indoor.humidity,enabled=True,
            automatic=automatic is True,away=away is True,asleep=asleep is True,
            offset=wall_offset,outside=(outdoor.temperature,outdoor.humidity),
            base=base,reserve=reserve,cap=cap,rise=rise)
        action=result['action']
        if action in ('check_input','check_outdoor'):
            return stop('data_missing')
        proposal=result.get('target') if action=='simulate_boost' else None
        # Must have observed a second, more recent sensor report after start/gap.
        if proposal is not None and (indoor.minute-first < 15):
            proposal=None
        status=('warning' if action in ('ventilate','warn','simulate_boost','check_effect','observe_recovery','observe')
                else 'monitoring')
        return {'status':status,'proposal':proposal,'mode':'simulation',
                'reason':action,'wall_rh':result.get('wall_rh'),
                'limited':result.get('limited',False),'reserve':reserve}


@dataclass(frozen=True)
class TestProfile:
    """Dummy, site-scoped notification settings. No real address or device needed."""
    site: str
    person: str
    mail: bool = False
    app: bool = False
    mail_configured: bool = False
    app_configured: bool = False


class TestConsole:
    """Trusted registry of simulated actor grants, separate from presence/scopes.
    Caller cannot supply a different scope or target endpoint per test request.
    An HA adapter must never accept client-supplied actor IDs as authentication.
    """
    __test__=False
    def __init__(self, profiles, grants):
        self._profiles={(p.site,p.person):p for p in profiles}
        self._grants={actor:frozenset(keys) for actor,keys in grants.items()}

    def test_selected(self, actor, site, person, *, confirmed=False):
        key=(site,person)
        if key not in self._grants.get(actor,()) or key not in self._profiles:
            raise PermissionError('Auswahl nicht erlaubt')
        if confirmed is not True:
            raise ValueError('Testnachricht ausdrücklich bestätigen')
        p=self._profiles[key]
        results=[]
        for channel,checked,configured in [('email',p.mail,p.mail_configured),('push',p.app,p.app_configured)]:
            if checked is True:
                results.append({'channel':channel,'status':'simulated' if configured is True else 'missing_endpoint',
                                'receipt':'not_sent'})
        return tuple(results)


def delivery_status(*, simulated=False, accepted=False, receipt_confirmed=False):
    """Label independently attested results; never infer receipt from acceptance."""
    if simulated:
        return 'simulated', 'not_sent'
    if receipt_confirmed and not accepted:
        raise ValueError('Zustellung ohne Versandbestätigung nicht ableitbar')
    if accepted:
        return 'request_accepted', 'confirmed' if receipt_confirmed else 'unverified'
    return 'not_accepted', 'unverified'

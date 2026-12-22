"""Real HTTP, synthetic native; no production sessions, approval or audio.

127.0.0.2 stands in for the LAN address: it is a second real local address, so the
server sees a true socket address and nothing has to be patched or reachable.
"""
import http.client,json,os,socket,sys,time,threading,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from garage_audio import webserver
from garage_audio.application import SCHEMAS,VIEWER_OPERATIONS
from garage_audio.speaker_controller import Controller
from tests.speaker_browser_fixture import AppFixture,NativeFixture

# Together with VIEWER_OPERATIONS this must name every operation, so that adding one
# forces a decision about who may call it.
OPERATOR_OPERATIONS=frozenset('''
agent.cancel agent.config.set agent.run agent.session.create
audio.config.apply audio.config.confirm audio.config.propose audio.config.revert audio.config.rollback audio.config.validate
audio.measure.abort audio.measure.start
calibration.analyze calibration.cancel calibration.capture.import calibration.correction.apply calibration.correction.prepare
calibration.correction.rollback calibration.correction.verify calibration.plan calibration.propose candidates.save
commissioning.start commissioning_proof.analyze commissioning_proof.freeze
dsp.mute dsp.sub_trim dsp.unmute dsp.volume jobs.cancel jobs.execute jobs.request
listening_profiles.archive listening_profiles.bind listening_profiles.clone listening_profiles.create listening_profiles.update
measurements.import playback.clear playback.next playback.pause playback.play playback.play_url playback.stop
profiles.apply profiles.edit profiles.import_rew profiles.save
rooms.annotate rooms.archive rooms.confirm rooms.create rooms.photo_upload rooms.update sessions.create
setup.config.set setup.spotify.begin setup.spotify.configure setup.spotify.flow.abort setup.spotify.flow.get
setup.spotify.flow.submit setup.spotify.reconfigure
audio.config.apply_direct audio.measure.start_direct calibration.correction.apply_direct agent_ask alsa_status
audio_ab_compare audio_crossover_set audio_mute_set audio_preset_apply audio_preset_list audio_sub_trim_set
audio_volume_get audio_volume_set calibration_apply calibration_start calibration_status dsp_eq_set
dsp_filters_apply dsp_revert dsp_status hardware_inspect health_check listening_profile_activate
listening_profile_create listening_profile_get listening_profile_guide listening_profile_list
listening_profile_update logs_read ma_enrollment_status measurement_abort measurement_import measurement_read
measurement_start measurement_status pipewire_status playback_browse playback_next playback_pause
playback_play playback_previous playback_queue_add playback_queue_clear playback_queue_get playback_search
playback_source_switch playback_status playback_stop recovery_run recovery_status room_annotate room_archive
room_confirm room_correction_apply room_correction_propose room_create room_get room_list room_update
setup_configure setup_status spotify_setup_status system_capabilities system_status'''.split())

class RecordingApp(AppFixture):
    def __init__(self):
        super().__init__();self.calls=[];self.invalidated=[]
        self.jobs.invalidate_all=self.invalidated.append
    def execute(self,operation,args):
        self.calls.append(operation)
        return {'ok':True,'result':[] if operation.endswith('.list') else {},'error':None}

class TrustedLanTests(unittest.TestCase):
    def setUp(self):
        self.controller=Controller(NativeFixture());self.previous=webserver.speaker_request
        webserver.speaker_request=self.controller.execute
        self.server=webserver.Server(('0.0.0.0',0),RecordingApp(),'ISOLATED-TOKEN',Path(__file__).resolve().parents[1]/'web')
        self.port=self.server.server_address[1];self.lan=f'127.0.0.2:{self.port}';self.local=f'127.0.0.1:{self.port}'
        self.server.authorities.add(self.lan);self.server.trusted_lan_authority=self.lan
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
    def tearDown(self):
        self.server.shutdown();self.server.server_close();webserver.speaker_request=self.previous
    def call(self,path,body=None,cookie='',headers=None,address='127.0.0.2'):
        h={'Host':self.lan,'Origin':'http://'+self.lan,'Content-Type':'application/json'}
        if cookie:h['Cookie']=cookie
        h.update(headers or {});c=http.client.HTTPConnection(address,self.port,timeout=3)
        c.request('POST' if body is not None else 'GET',path,json.dumps(body) if body is not None else None,h)
        r=c.getresponse();raw=r.read();cookies=r.headers.get_all('Set-Cookie') or [];status=r.status;c.close()
        return status,json.loads(raw) if path.startswith('/api/') else raw.decode(),cookies
    def session(self):
        status,v,h=self.call('/api/session');self.assertEqual(status,200)
        self.assertEqual({k:v['result'][k] for k in ('role','access_mode','can_mutate')},
                         {'role':'viewer','access_mode':'trusted-lan','can_mutate':False})
        self.assertIn('HttpOnly; SameSite=Strict',h[0]);return h[0].split(';')[0],v['result']['csrf']
    def test_no_lock_session_reads_and_csrf_mutations(self):
        cookie,csrf=self.session()
        self.assertEqual(self.call('/api/status',cookie=cookie)[0],200)
        self.assertEqual(self.call('/api/operations',{'operation':'profiles.list','args':{}},cookie)[0],403)
        self.assertEqual(self.call('/api/operations',{'operation':'profiles.list','args':{}},cookie,{'X-CSRF-Token':csrf})[0],200)
        html=self.call('/')[1];self.assertIn('data-trusted-lan="true"',html);self.assertIn('<section hidden id="login-panel"',html)
        self.assertNotIn('Request phone access',html)
    def operation(self,name,session,body=None):
        return self.call('/api/operations',body or {'operation':name,'args':{}},session[0],{'X-CSRF-Token':session[1]})
    def test_every_operation_is_classified_and_enforced(self):
        self.assertEqual(VIEWER_OPERATIONS|OPERATOR_OPERATIONS,set(SCHEMAS))
        self.assertFalse(VIEWER_OPERATIONS&OPERATOR_OPERATIONS)
        session=self.session();app=self.server.app
        for name in sorted(OPERATOR_OPERATIONS)+['unknown.operation','',None,['status'],{'status':1}]:
            with self.subTest(operation=name):
                status,v,_=self.operation(name,session)
                self.assertEqual((status,v['ok'],v['result'],v['error']['code']),(403,False,None,'operator_session_required'))
        self.assertEqual(app.calls,[])
        for name in sorted(VIEWER_OPERATIONS):
            with self.subTest(operation=name):self.assertEqual(self.operation(name,session)[0],200)
        self.assertEqual(app.calls,sorted(VIEWER_OPERATIONS))
    def test_token_on_lan_address_unlocks_changes(self):
        status,v,h=self.call('/api/login',{'token':'ISOLATED-TOKEN'});self.assertEqual(status,200)
        self.assertEqual((v['result']['role'],v['result']['access_mode'],v['result']['can_mutate']),('automation','token',True))
        cookie=h[0].split(';')[0]
        self.assertEqual(self.operation('audio.config.propose',(cookie,v['result']['csrf']))[0],200)
        self.assertEqual(self.call('/api/session',cookie=cookie)[1]['result'],v['result'])
    def test_trusted_host_on_loopback_socket_is_not_admitted(self):
        self.assertEqual(self.call('/api/session',address='127.0.0.1')[0],401)
        self.assertNotIn('data-trusted-lan="true"',self.call('/',address='127.0.0.1')[1])
        cookie,csrf=self.session()
        self.assertEqual(self.call('/api/session',cookie=cookie,address='127.0.0.1')[0],401)
        self.assertEqual(self.call('/api/operations',{'operation':'audio.status','args':{}},cookie,{'X-CSRF-Token':csrf},'127.0.0.1')[0],401)
        self.assertEqual(self.call('/api/setup/ma/enroll',{},cookie,{'X-CSRF-Token':csrf},'127.0.0.1')[0],403)
        self.assertEqual(self.server.app.calls,[])
    def test_viewer_logout_leaves_operator_jobs(self):
        cookie,csrf=self.session()
        self.assertEqual(self.call('/api/logout',{},cookie,{'X-CSRF-Token':csrf})[0],200)
        self.assertEqual(self.server.app.invalidated,[]);self.assertFalse(self.server.sessions)
        _,v,h=self.call('/api/login',{'token':'ISOLATED-TOKEN'})
        self.assertEqual(self.call('/api/logout',{},h[0].split(';')[0],{'X-CSRF-Token':v['result']['csrf']})[0],200)
        self.assertEqual(self.server.app.invalidated,['automation_logout'])
    def test_docker_speaker_stop_only(self):
        cookie,csrf=self.session();h={'X-CSRF-Token':csrf}
        with patch.dict(os.environ,{'GARAGE_DEPLOYMENT_MODE':'docker'}):
            self.assertEqual(self.call('/api/speakers/stop',{},cookie,h)[0],200)
            self.assertEqual(self.call('/api/speakers/status',cookie=cookie)[0],200)
            self.assertEqual(self.call('/api/speakers/setup',{},cookie,h)[0],403)
        self.assertEqual(self.server.app.calls,['audio.stop','audio.status'])
    def test_token_default_and_localhost_not_auto_admitted(self):
        local={'Host':self.local,'Origin':'http://'+self.local}
        self.assertEqual(self.call('/api/session',headers=local)[0],401)
        cookie,_=self.session();self.assertEqual(self.call('/api/session',cookie=cookie,headers=local)[0],401)
        self.assertEqual(self.call('/api/login',{'token':'ISOLATED-TOKEN'},headers=local)[0],200)
        self.server.trusted_lan_authority=None
        self.assertEqual(self.call('/api/session')[0],401)
        self.assertNotIn('data-trusted-lan="true"',self.call('/')[1])
    def test_host_origin_fetch_and_old_human_denials(self):
        for h in ({'Host':'evil.invalid'},{'Origin':'http://evil.invalid'},{'Sec-Fetch-Site':'cross-site'}):
            self.assertEqual(self.call('/api/session',headers=h)[0],403)
        self.assertEqual(self.call('/api/human/login',{})[0],403)
    @patch.dict(os.environ,{'GARAGE_DEPLOYMENT_MODE':'legacy-native'})
    def test_legacy_stop_available_but_setup_and_enable_are_operator_only(self):
        cookie,csrf=self.session();h={'X-CSRF-Token':csrf}
        status,v,headers=self.call('/api/speakers/session',{},cookie,h);self.assertEqual(status,200)
        self.assertFalse(v['result'].get('paired',False));speaker_csrf=v['result']['csrf']
        combined=cookie+'; '+headers[0].split(';')[0];h['X-Speaker-CSRF']=speaker_csrf
        self.assertEqual(self.call('/api/speakers/status',cookie=combined)[0],200)
        for command,body in (('enable',{'action':'NOT-A-HUMAN-ACTION'}),('setup',{}),('action',{})):
            status,v,_=self.call('/api/speakers/'+command,body,combined,h)
            self.assertEqual((status,v['error']['code']),(403,'operator_session_required'))
        self.assertIsNone(self.controller.worker)
        self.assertEqual(self.call('/api/speakers/stop',{},combined,h)[0],200)
        self.assertEqual(self.call('/api/logout',{},combined,h)[0],200)
        self.assertFalse(self.controller.realm.sessions)
        self.assertEqual(self.call('/api/phone/request',{})[0],401)
    def test_admission_bounds_restart_and_reuse(self):
        cookie,_=self.session();self.assertFalse(self.call('/api/session',cookie=cookie)[2])
        self.server.lan_admissions=[time.time()]*60
        self.assertEqual(self.call('/api/session')[0],429)
        self.assertEqual(self.call('/api/session',cookie=cookie)[0],200)
        self.server.lan_admissions=[];self.server.sessions.clear()
        self.assertEqual(self.call('/api/session',cookie=cookie)[0],200)

def host_address():
    """This host's own non-loopback IPv4 address, or None. A UDP connect sends nothing."""
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as probe:
        try:probe.connect(('192.0.2.1',9))
        except OSError:return None
        address=probe.getsockname()[0]
    return None if address.startswith('127.') or address=='0.0.0.0' else address

class ListenerTests(unittest.TestCase):
    """Which listener and socket address may back the trusted Host, whose IP is not local here."""
    def admitted(self,bind,address,host=None):
        """The /api/session status and result, after checking that the page agrees."""
        server=webserver.Server((bind,0),AppFixture(),'ISOLATED-TOKEN',Path(__file__).resolve().parents[1]/'web')
        port=server.server_address[1];lan=f'198.51.100.10:{port}';other=f'127.0.0.1:{port}'
        server.authorities.update((lan,other));server.trusted_lan_authority=lan
        thread=threading.Thread(target=server.serve_forever,kwargs={'poll_interval':.02},daemon=True);thread.start()
        try:
            replies=[]
            for path in ('/api/session','/'):
                c=http.client.HTTPConnection(address,port,timeout=3)
                c.request('GET',path,headers={'Host':{None:lan,'other':other}.get(host,host)})
                r=c.getresponse();replies.append((r.status,r.read().decode()));c.close()
            status,v=replies[0][0],json.loads(replies[0][1])
            self.assertEqual('data-trusted-lan="true"' in replies[1][1],status==200)
            self.assertEqual(len(server.sessions),int(status==200))
            return status,v['result']
        finally:server.shutdown();thread.join();server.server_close()
    def assert_viewer(self,reply):
        status,result=reply;self.assertEqual(status,200)
        self.assertEqual((result['role'],result['access_mode'],result['can_mutate']),('viewer','trusted-lan',False))
    def external(self):
        address=host_address()
        if not address:self.skipTest('no non-loopback IPv4 address on this host')
        return address
    def test_wildcard_bind_rejects_loopback_spoof(self):
        for address in ('127.0.0.1','127.0.0.3'):
            with self.subTest(address=address):self.assertEqual(self.admitted('0.0.0.0',address)[0],401)
    def test_wildcard_bind_admits_viewer_on_non_loopback_address(self):
        # As in the container: the socket has a bridge address, not the trusted IP.
        address=self.external();self.assert_viewer(self.admitted('0.0.0.0',address))
        self.assertEqual(self.admitted('0.0.0.0',address,'other')[0],401)
        self.assertEqual(self.admitted('0.0.0.0',address,'evil.invalid')[0],403)
    def test_listener_on_another_specific_address_is_rejected(self):
        address=self.external();self.assertEqual(self.admitted(address,address)[0],401)
    def test_loopback_only_listener_uses_host_alone(self):
        self.assert_viewer(self.admitted('127.0.0.1','127.0.0.1'))
        self.assertEqual(self.admitted('127.0.0.1','127.0.0.1','other')[0],401)

if __name__=='__main__':unittest.main()

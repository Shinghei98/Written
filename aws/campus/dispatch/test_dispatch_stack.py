"""Offline checks for the obligations of the live launch topology."""
import unittest
import stacks_phone as cf
import replay

ACCOUNT = '111111111111'
SECRET = 'arn:aws:secretsmanager:us-east-1:' + ACCOUNT + ':secret:written/staging/'
VPC = 'vpc-' + '0'*17


def target(lane):
    return {"Job":f"arn:aws:ecs:us-east-1:{ACCOUNT}:task-definition/{lane}:1",
            "Pull":f"arn:aws:iam::{ACCOUNT}:role/{lane}"}


class Dispatch(unittest.TestCase):
    def setUp(self):
        self.secrets = {n: SECRET+'phone-'+'f'*16+'/'+n+'-XXXXXX' for n in ('pet','origin','broker','client')}
        self.secrets["artist"] = SECRET+"pet-TEST99"
        self.cfg = dict(account=ACCOUNT, cluster=f'arn:aws:ecs:us-east-1:{ACCOUNT}:cluster/test',
            group='sg-'+'2'*17, subnets=['subnet-'+d*17 for d in '01'], project=cf.PROJECT,
            secret=SECRET+'phone-a/dispatcher-TEST01',pet=target("pet"),origin=target("origin"))

    def test_boundaries(self):
        for name, keys in [('pet',{'pet','broker','artist'}), ('origin',{'origin'}), ('client',{'client'})]:
            t = cf.task(ACCOUNT,VPC,name,self.secrets)["Resources"]
            self.assertNotIn('TaskRoleArn', t['Job']['Properties'])
            c, = t['Job']['Properties']['ContainerDefinitions']
            self.assertEqual({s["ValueFrom"] for s in c["Secrets"]},{self.secrets[x] for x in keys})
            self.assertTrue(c["Image"].endswith('@'+cf.DIGEST))
            self.assertNotIn('SecurityGroupIngress',t['Network']['Properties'])
            compile(c['Command'][0],name,"exec")
        with self.assertRaises(ValueError):
            cf.task(ACCOUNT,VPC,'pet',dict(self.secrets,pet=self.secrets['origin']))

    def test_scheduler(self):
        r=cf.launcher(**self.cfg,enabled=False)['Resources']
        self.assertEqual(r['Heartbeat']['Properties']['State'],'DISABLED')
        self.assertEqual(r['Permit']['Properties']['SourceAccount'], ACCOUNT)
        self.assertEqual(r['Permit']['Properties']['SourceArn'], cf.att("Heartbeat"))
        self.assertEqual(r['InvokeConfig']['Properties']['MaximumRetryAttempts'],0)
        grants=r['Role']['Properties']['Policies'][0]['PolicyDocument']['Statement']
        resources={s['Action']:s['Resource'] for s in grants if type(s['Action']) is str}
        self.assertEqual(resources['ecs:RunTask'],[target(x)['Job'] for x in ('pet','origin')])
        self.assertEqual(resources['iam:PassRole'],[target(x)['Pull'] for x in ('pet','origin')])
        self.assertEqual(resources['secretsmanager:GetSecretValue'],self.cfg['secret'])
        with self.assertRaises(ValueError):
            cf.launcher(**dict(self.cfg,origin=target('pet')))
        with self.assertRaises(ValueError):
            cf.launcher(**dict(self.cfg,pet=dict(target('pet'),Job=target('pet')['Job'][:-2])))

    def test_schedule_requires_explicit_enable(self):
        for flags, state in [({}, 'DISABLED'), (dict(enabled=True), 'ENABLED')]:
            r = cf.launcher(**self.cfg, **flags)['Resources']
            self.assertEqual(r['Heartbeat']['Properties']['State'], state)
        for flag in ['enabled', 'reserved']:
            for value in ['false', 'true', 1, None]:
                with self.subTest(flag=flag, value=value), self.assertRaises(ValueError):
                    cf.launcher(**self.cfg, **{flag: value})

    def test_reject_unscoped_iam_targets(self):
        for field, value in [('account', '*'), ('secret', SECRET + '*'),
                             ('secret', SECRET + 'dispatcher-??????'),
                             ('cluster', self.cfg['cluster'] + '*')]:
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                cf.launcher(**dict(self.cfg, **{field: value}))

    def test_isolated_schema(self):
        with self.assertRaises(ValueError):
            replay.migration('x'*20)
        sql=replay.migration(cf.PROJECT)
        self.assertNotIn('private.',sql.replace('private.personality_jobs',''))
        self.assertIn('written_phone.pet_ticket_current(',sql)
        self.assertIn('written_test_pet_sticker(',sql)
        self.assertIn('only_test_accounts',sql)
        self.assertIn('one_paint',sql)
        self.assertNotIn('drop table',sql.lower())

import app, argparse, getpass
p=argparse.ArgumentParser();p.add_argument('action',choices=['add','disable']);p.add_argument('username');p.add_argument('--role',choices=['manager','seller','accountant'],default='manager');a=p.parse_args()
app.init()
with app.connect() as c:
 app.migrate(c)
 if a.action=='add':app.create_user(c,a.username,getpass.getpass('Password: '),a.role)
 else:c.execute('UPDATE users SET active=0 WHERE username=?',(a.username,))

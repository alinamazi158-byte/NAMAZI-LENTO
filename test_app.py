import unittest,tempfile,os
import app
class Test(unittest.TestCase):
 def test_users(self):
  with tempfile.TemporaryDirectory() as t:
   app.DB=os.path.join(t,"test.db");app.init()
   with app.connect() as c:
    app.migrate(c);app.create_user(c,"manager2","long-password-123")
    self.assertTrue(app.verify_user(c,"manager2","long-password-123"))
    self.assertFalse(app.verify_user(c,"manager2","wrong"))
    self.assertFalse(app.verify_user(c,"missing","wrong"))
    c.execute("UPDATE users SET active=0")
    self.assertFalse(app.verify_user(c,"manager2","long-password-123"))
 def test_flow(self):
  with tempfile.TemporaryDirectory() as t:
   app.DB=os.path.join(t,'test.db');app.init()
   with app.connect() as c:
    app.migrate(c)
    c.execute("INSERT INTO products(name,sku,price) VALUES('battery','b',200)")
    c.execute("INSERT INTO parties(name) VALUES('test')")
    d=dict(product=1,party=1,qty=2,price=100,paid=200,kind='purchase',token='p',serials='a,b');app.post(c,d)
    d.update(qty=1,price=200,paid=0,kind='sale',token='s',serials='a');i=app.post(c,d)
    self.assertEqual(app.post(c,d),i)
    d.update(token='s2',serials='')
    with self.assertRaises(ValueError):app.post(c,d)
    app.contract(c,dict(doc=i,fee=20,count=2,due='2027-01-01'))
    app.extra(c,dict(kind='receipt',token='r',doc=i,amount=110))
    self.assertEqual(c.execute('SELECT sum(debit-credit) FROM journal').fetchone()[0],0)
    self.assertEqual(c.execute('SELECT sum(amount) FROM schedules').fetchone()[0],220)
    self.assertEqual(c.execute('SELECT qty FROM products').fetchone()[0],1)
 def test_inventory_exact(self):
  with tempfile.TemporaryDirectory() as t:
   app.DB=os.path.join(t,'test.db');app.init()
   with app.connect() as c:
    app.migrate(c)
    c.execute("INSERT INTO products(name,sku,price) VALUES('battery','b',200)")
    c.execute("INSERT INTO parties(name) VALUES('test')")
    d=dict(product=1,party=1,qty=1,price=100,paid=0,kind='purchase',token='p',serials='a');app.post(c,d)
    d.update(price=201,token='p2',serials='');app.post(c,d)
    d.update(kind='sale',price=300,token='s',serials='a');app.post(c,d)
    d.update(token='s2',serials='');app.post(c,d)
    self.assertEqual(c.execute("SELECT sum(debit-credit) FROM journal WHERE account='inventory'").fetchone()[0],0)
    self.assertEqual(c.execute("SELECT sum(cost) FROM docs WHERE kind='sale'").fetchone()[0],301)
if __name__=='__main__':unittest.main()

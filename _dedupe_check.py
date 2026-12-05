import sys
sys.path.insert(0, r"D:\Tools\db\v2")
sys.stdout.reconfigure(encoding="utf-8")
import dbask
c = dbask.Cdp()
imgs = c.answer_images()
print("当前页面图片去重后:", [(i["w"], i["h"], i["src"][-28:]) for i in imgs])

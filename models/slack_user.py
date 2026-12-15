from sqlalchemy import Column, String


from config import dec_base


class SlackUser(dec_base):
    __tablename__ = "slackuser"

    id = Column('id', String, primary_key=True)
    name = Column('name', String)
    display_name = Column('display_name', String)
    real_name = Column('real_name', String)

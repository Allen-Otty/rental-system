from django.contrib.gis import admin

from .models import Constituency, County, SubCounty, Ward

for model in (County, SubCounty, Constituency, Ward):
    admin.site.register(model, admin.GISModelAdmin)

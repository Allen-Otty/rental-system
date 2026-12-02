import json

from django.db.models import Count
from rest_framework import generics, permissions
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.properties.models import Unit

from .models import Constituency, County, SubCounty, Ward

LEVELS = {
    "county": (County, "property__county_id", "county_id"),
    "subcounty": (SubCounty, "property__subcounty_id", "county_id"),
    "constituency": (Constituency, "property__constituency_id", "county_id"),
    "ward": (Ward, "property__ward_id", "constituency_id"),
}


def _geometry(obj, request):
    if request.query_params.get("geometry") not in ("1", "true"):
        return None
    try:
        tol = min(max(float(request.query_params.get("simplify", "0.002")), 0.0), 0.5)
    except ValueError:
        tol = 0.002
    if obj.geom is None:
        return None
    geom = obj.geom.simplify(tol, preserve_topology=True) if tol else obj.geom
    return json.loads(geom.geojson)


class AreaSerializerMixin:
    def to_rep(self, obj, request, **extra):
        result = {"id": obj.id, "code": obj.code, "name": obj.name, **extra}
        geometry = _geometry(obj, request)
        if geometry is not None:
            result["geometry"] = geometry
        return result


class CountyListView(AreaSerializerMixin, APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        return Response([self.to_rep(c, request) for c in County.objects.all()])


class SubCountyListView(AreaSerializerMixin, APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        qs = SubCounty.objects.select_related("county")
        if request.query_params.get("county"):
            qs = qs.filter(county_id=request.query_params["county"])
        return Response([self.to_rep(s, request, county=s.county_id) for s in qs])


class ConstituencyListView(AreaSerializerMixin, APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        qs = Constituency.objects.select_related("county")
        if request.query_params.get("county"):
            qs = qs.filter(county_id=request.query_params["county"])
        return Response([self.to_rep(c, request, county=c.county_id) for c in qs])


class WardListView(AreaSerializerMixin, APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        qs = Ward.objects.select_related("constituency", "subcounty", "county")
        params = request.query_params
        if params.get("constituency"):
            qs = qs.filter(constituency_id=params["constituency"])
        if params.get("subcounty"):
            qs = qs.filter(subcounty_id=params["subcounty"])
        if params.get("county"):
            qs = qs.filter(county_id=params["county"])
        if params.get("q"):
            qs = qs.filter(name__icontains=params["q"])
        return Response([self.to_rep(w, request, constituency=w.constituency_id,
                                     subcounty=w.subcounty_id, county=w.county_id) for w in qs[:500]])


class WardDetailView(AreaSerializerMixin, generics.RetrieveAPIView):
    permission_classes = [permissions.AllowAny]
    queryset = Ward.objects.select_related("constituency", "subcounty", "county")

    def retrieve(self, request, *args, **kwargs):
        ward = self.get_object()
        return Response(self.to_rep(ward, request, constituency=ward.constituency_id,
                                    subcounty=ward.subcounty_id, county=ward.county_id))


class AvailabilityCountsView(APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        level = request.query_params.get("level", "county")
        if level not in LEVELS:
            return Response({"detail": "level must be county, subcounty, constituency or ward."}, status=400)
        model, group_field, parent_field = LEVELS[level]
        parent = None if level == "county" else request.query_params.get(parent_field.replace("_id", ""))
        areas = model.objects.all()
        if parent:
            areas = areas.filter(**{parent_field: parent})
        counts = dict(Unit.objects.public().exclude(**{group_field: None}).values_list(group_field)
                      .annotate(n=Count("id")).values_list(group_field, "n"))
        return Response([{"id": area.id, "code": area.code, "name": area.name,
                          "available_units": counts.get(area.id, 0)} for area in areas.only("id", "code", "name")])

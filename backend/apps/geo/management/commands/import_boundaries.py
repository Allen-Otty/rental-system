"""Import county, sub-county, constituency and ward boundaries from ward-level GeoJSON.

Pass the source's actual administrative sub-county property with --subcounty-field.
Constituencies remain a separate level and are never silently treated as sub-counties.
Only import boundary data after verifying provenance, accuracy and licence.
"""
import json

from django.contrib.gis.db.models import Union
from django.contrib.gis.geos import GEOSGeometry, MultiPolygon, Polygon
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.geo.models import Constituency, County, SubCounty, Ward


def as_multipolygon(geom):
    if isinstance(geom, Polygon):
        return MultiPolygon(geom, srid=4326)
    if isinstance(geom, MultiPolygon):
        return geom
    polygons = [g for g in getattr(geom, "__iter__", lambda: [])() if isinstance(g, Polygon)]
    if polygons:
        return MultiPolygon(*polygons, srid=4326)
    raise ValueError(f"Unsupported geometry type {geom.geom_type}")


class Command(BaseCommand):
    help = "Import ward boundaries and dissolve their parent administrative areas."

    def add_arguments(self, parser):
        parser.add_argument("path")
        parser.add_argument("--county-field", default="county")
        parser.add_argument("--subcounty-field", default="subcounty")
        parser.add_argument("--constituency-field", default="constituency")
        parser.add_argument("--ward-field", default="ward")
        parser.add_argument("--county-code-field", default="")
        parser.add_argument("--subcounty-code-field", default="")
        parser.add_argument("--constituency-code-field", default="")
        parser.add_argument("--ward-code-field", default="")

    @transaction.atomic
    def handle(self, *args, **options):
        try:
            with open(options["path"], encoding="utf-8") as source:
                data = json.load(source)
        except (OSError, ValueError) as exc:
            raise CommandError(f"Cannot read GeoJSON: {exc}")
        features = data.get("features") or []
        if not features:
            raise CommandError("No features found.")

        def prop(properties, field):
            if not field:
                return ""
            for key, value in properties.items():
                if key.lower() == field.lower():
                    return str(value).strip() if value is not None else ""
            return ""

        imported = skipped = 0
        for feature in features:
            properties = feature.get("properties") or {}
            county_name = prop(properties, options["county_field"]).title()
            subcounty_name = prop(properties, options["subcounty_field"]).title()
            constituency_name = prop(properties, options["constituency_field"]).title()
            ward_name = prop(properties, options["ward_field"]).title()
            if not (county_name and constituency_name and ward_name and feature.get("geometry")):
                skipped += 1
                continue
            geometry = GEOSGeometry(json.dumps(feature["geometry"]), srid=4326)
            if not geometry.valid:
                geometry = geometry.buffer(0)
            try:
                geometry = as_multipolygon(geometry)
            except ValueError:
                skipped += 1
                continue
            county, _ = County.objects.get_or_create(
                name=county_name, defaults={"code": prop(properties, options["county_code_field"])}
            )
            constituency, _ = Constituency.objects.get_or_create(
                county=county, name=constituency_name,
                defaults={"code": prop(properties, options["constituency_code_field"])}
            )
            subcounty = None
            if subcounty_name:
                subcounty, _ = SubCounty.objects.get_or_create(
                    county=county, name=subcounty_name,
                    defaults={"code": prop(properties, options["subcounty_code_field"])}
                )
            Ward.objects.update_or_create(
                constituency=constituency, name=ward_name,
                defaults={"county": county, "subcounty": subcounty,
                          "code": prop(properties, options["ward_code_field"]), "geom": geometry}
            )
            imported += 1

        for model, lookup in ((SubCounty, "wards__geom"), (Constituency, "wards__geom"), (County, "wards__geom")):
            for area in model.objects.annotate(union_geom=Union(lookup)):
                if area.union_geom is not None:
                    area.geom = as_multipolygon(area.union_geom)
                    area.save(update_fields=["geom"])

        self.stdout.write(self.style.SUCCESS(
            f"Imported {imported} wards ({skipped} skipped). {County.objects.count()} counties, "
            f"{SubCounty.objects.count()} sub-counties, {Constituency.objects.count()} constituencies."
        ))
        if skipped:
            self.stdout.write(self.style.WARNING("Skipped features were missing required names or geometry; check field options."))

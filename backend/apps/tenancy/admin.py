from django.contrib import admin

from . import models

for m in (models.Lease, models.RentInvoice, models.RentPayment, models.MaintenanceRequest, models.Vendor, models.ViewingRequest, models.RentalApplication, models.RentalBooking, models.LandlordPaymentDestination):
    admin.site.register(m)

import django_filters

from .models import InventoryDocument


class InventoryDocumentFilter(django_filters.FilterSet):
    technician_id = django_filters.NumberFilter(field_name='technician_id')
    squad_id = django_filters.NumberFilter(field_name='squad_id')
    invoice_number = django_filters.CharFilter(field_name='invoice_number', lookup_expr='icontains')
    external_reference = django_filters.CharFilter(field_name='external_reference', lookup_expr='icontains')
    date_from = django_filters.DateFilter(field_name='created_at', lookup_expr='date__gte')
    date_to = django_filters.DateFilter(field_name='created_at', lookup_expr='date__lte')

    class Meta:
        model = InventoryDocument
        fields = [
            'document_type',
            'status',
            'technician_id',
            'squad_id',
            'invoice_number',
            'external_reference',
            'date_from',
            'date_to',
        ]

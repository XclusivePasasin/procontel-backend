from django.urls import path
from rest_framework import routers
from squad_api_app.views import SquadViewSet, SquadSecurity, UserViewSet

router = routers.DefaultRouter()
router.register(r'', SquadViewSet, basename='squads')
router.register(r'squad_security', SquadSecurity, basename='squad_security')

user_list = UserViewSet.as_view({'get': 'list', 'post': 'create'})
user_detail = UserViewSet.as_view({'get': 'retrieve', 'patch': 'partial_update', 'put': 'update', 'delete': 'destroy'})

urlpatterns = [
	path('users/', user_list, name='users-list'),
	path('users/<int:pk>/', user_detail, name='users-detail'),
]

urlpatterns += router.urls
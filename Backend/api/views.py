import logging
from rest_framework import viewsets, status
from rest_framework.views import APIView
from rest_framework.decorators import action
from rest_framework.response import Response
from django.shortcuts import get_object_or_404
from django.contrib.auth.hashers import check_password
from rest_framework import filters
from django.db import models
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.exceptions import PermissionDenied

from .permissions import IsAdminRole, IsVendedorOrReadOnly, IsOwnerOrAdmin
from .models import (
    Usuario,
    Producto,
    Carrito,
    DetalleCarrito,
    OrdenCompra,
    DetalleOrden,
)

from .serializers import (
    UsuarioSerializer,
    UsuarioCreateSerializer,
    LoginSerializer,
    ProductoSerializer,
    CarritoSerializer,
    DetalleCarritoSerializer,
    OrdenCompraSerializer,
    DetalleOrdenSerializer,
    PerfilUpdateSerializer,
)
logger = logging.getLogger('security')

# REGISTRO (US 01)


class RegistroView(APIView):
    """
    POST /api/auth/register/

    Registra un nuevo usuario.
    """

    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'register'

    def post(self, request):

        serializer = UsuarioCreateSerializer(data=request.data)

        if not serializer.is_valid():
            return Response(
                serializer.errors,
                status=status.HTTP_400_BAD_REQUEST
            )

        usuario = serializer.save()

        return Response({
            'id_usuario': usuario.id_usuario,
            'nombre': usuario.nombre,
            'apellido': usuario.apellido,
            'email': usuario.email,
            'rol': usuario.rol,
            'mensaje': 'Registro exitoso'
        }, status=status.HTTP_201_CREATED)
    

# LOGIN 

class LoginView(APIView):

    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'login'

    def post(self, request):

        serializer = LoginSerializer(data=request.data)

        if not serializer.is_valid():
            return Response(
                serializer.errors,
                status=status.HTTP_400_BAD_REQUEST
            )

        email = serializer.validated_data['email']
        password = serializer.validated_data['password']

        usuario = Usuario.objects.filter(email=email).first()

        # Usuario no registrado
        if not usuario:
            logger.warning(
        "Inicio de sesión fallido | accion=login | recurso=autenticacion | resultado=DENEGADO"
    )
            return Response({
                'error': 'Usuario no registrado'
            }, status=status.HTTP_404_NOT_FOUND)

        # Contraseña incorrecta
        if not check_password(password, usuario.password):
            logger.warning(
        "Inicio de sesión fallido | usuario=%s | accion=login | recurso=autenticacion | resultado=DENEGADO",
        usuario.id_usuario
    )
            return Response({
                'error': 'Credenciales incorrectas'
            }, status=status.HTTP_401_UNAUTHORIZED)

        refresh = RefreshToken.for_user(usuario)
        refresh['rol'] = usuario.rol
        refresh['email'] = usuario.email

        return Response({
            'id_usuario': usuario.id_usuario,
            'nombre': usuario.nombre,
            'apellido': usuario.apellido,
            'email': usuario.email,
            'rol': usuario.rol,
            'access': str(refresh.access_token),
            'refresh': str(refresh),
            'mensaje': 'Login exitoso'
        }, status=status.HTTP_200_OK)
    

# CRUD COMPLETO

class UsuarioViewSet(viewsets.ModelViewSet):
    """
    CRUD completo para Usuario.
    Requiere rol de Administrador.

    GET    /api/usuarios/          → listar
    POST   /api/usuarios/          → crear (requiere password + password_confirm)
    GET    /api/usuarios/{id}/     → detalle
    PUT    /api/usuarios/{id}/     → actualizar completo
    PATCH  /api/usuarios/{id}/     → actualizar parcial
    DELETE /api/usuarios/{id}/     → eliminar
    """

    permission_classes = [IsAdminRole]
    queryset = Usuario.objects.all()

    def get_serializer_class(self):
        if self.action == 'create':
            return UsuarioCreateSerializer
        return UsuarioSerializer

    @action(detail=False, methods=['delete'], url_path='me',
            permission_classes=[IsAuthenticated])
    def eliminar_mi_cuenta(self, request):
        """
        DELETE /api/usuarios/me/
        Elimina la cuenta del usuario autenticado.
        """
        usuario = request.user

        if getattr(usuario, 'rol', None) == 'administrador':
            return Response(
                {'detail': 'Una cuenta de administrador no se puede eliminar desde la app.'},
                status=status.HTTP_403_FORBIDDEN
            )

        id_usuario = usuario.id_usuario
        usuario.delete()

        logger.warning(
            "Cuenta eliminada | usuario=%s | accion=eliminar_cuenta | recurso=usuario | resultado=OK",
            id_usuario
        )

        return Response(status=status.HTTP_204_NO_CONTENT)
    
    @eliminar_mi_cuenta.mapping.patch
    def actualizar_mi_perfil(self, request):
        """
        PATCH /api/usuarios/me/
        Edita nombre, apellido y email del usuario autenticado.
        El rol y la contraseña no se pueden cambiar desde acá.
        """
        serializer = PerfilUpdateSerializer(request.user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(UsuarioSerializer(request.user).data, status=status.HTTP_200_OK)

class ProductoViewSet(viewsets.ModelViewSet):
    """
    CRUD completo para Producto.
    Lectura pública. Escritura restringida a vendedores y administradores.

    GET    /api/productos-api/              → listar todos
    POST   /api/productos-api/              → crear producto (vendedor/admin)
    GET    /api/productos-api/{id}/         → detalle
    PUT    /api/productos-api/{id}/         → actualizar completo
    PATCH  /api/productos-api/{id}/         → actualizar parcial
    DELETE /api/productos-api/{id}/         → eliminar
    GET    /api/productos-api/?search=term  → filtrar por nombre
    GET    /api/productos-api/?vendedor=id  → filtrar por vendedor
    """

    permission_classes = [IsVendedorOrReadOnly]
    queryset = Producto.objects.select_related('id_usuario').all()
    serializer_class = ProductoSerializer

    def perform_create(self, serializer):
        if getattr(self.request.user, 'rol', None) == 'administrador' and 'id_usuario' in serializer.validated_data:
            serializer.save()
        else:
            serializer.save(id_usuario=self.request.user)

    def get_queryset(self):
        qs = super().get_queryset()
        search   = self.request.query_params.get('search')
        vendedor = self.request.query_params.get('vendedor')
        
        # la descripción (que funciona como filtro de categoría/palabra clave)
        if search:
            # Filtra si el término está en el nombre O en la descripción
            qs = qs.filter(
                models.Q(nombre__icontains=search) | 
                models.Q(descripcion__icontains=search)
            )
        if vendedor:
            qs = qs.filter(id_usuario=vendedor)
        return qs

    # Método para ver el detalle y evaluar la disponibilidad o si el producto está agotado
    def retrieve(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = self.get_serializer(instance)
        
        data = serializer.data
        
        # Evaluamos el stock para definir la disponibilidad
        if instance.stock > 0:
            data['disponibilidad'] = "Disponible"
            data['estado_stock'] = f"Hay {instance.stock} unidades en inventario."
        else:
            data['disponibilidad'] = "Agotado"
            data['estado_stock'] = "El producto no se encuentra disponible momentáneamente."
            
        return Response(data, status=status.HTTP_200_OK)


class CarritoViewSet(viewsets.ModelViewSet):
    """
    CRUD completo para Carrito.

    GET    /api/carritos/                            → listar
    POST   /api/carritos/                            → crear
    GET    /api/carritos/{id}/                       → detalle con items y total
    PUT    /api/carritos/{id}/                       → actualizar
    PATCH  /api/carritos/{id}/                       → actualizar parcial
    DELETE /api/carritos/{id}/                       → eliminar

    Acciones extra:
    POST   /api/carritos/{id}/agregar_item/          → agregar/actualizar producto
    DELETE /api/carritos/{id}/quitar_item/{prod_id}/ → quitar producto
    POST   /api/carritos/{id}/vaciar/                → vaciar carrito
    POST   /api/carritos/{id}/confirmar/             → generar OrdenCompra
    """

    permission_classes = [IsAuthenticated, IsOwnerOrAdmin]
    queryset = Carrito.objects.select_related('id_usuario').prefetch_related(
        'detalles__id_producto'
    ).all()
    serializer_class = CarritoSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        if getattr(user, 'rol', None) == 'administrador':
            usuario = self.request.query_params.get('usuario')
            if usuario:
                return qs.filter(id_usuario=usuario)
            return qs
        return qs.filter(id_usuario=user)

    def perform_create(self, serializer):
        if getattr(self.request.user, 'rol', None) == 'administrador' and 'id_usuario' in serializer.validated_data:
            serializer.save()
        else:
            serializer.save(id_usuario=self.request.user)

    @action(detail=True, methods=['post'], url_path='agregar_item')
    def agregar_item(self, request, pk=None):
        """Agrega un producto al carrito o actualiza su cantidad."""
        carrito = self.get_object()
        serializer = DetalleCarritoSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        producto = serializer.validated_data['id_producto']
        cantidad = serializer.validated_data['cantidad']

        item, created = DetalleCarrito.objects.get_or_create(
            id_carrito=carrito,
            id_producto=producto,
            defaults={'cantidad': cantidad},
        )
        if not created:
            item.cantidad = cantidad
            item.save()

        return Response(DetalleCarritoSerializer(item).data, status=status.HTTP_200_OK)

    @action(detail=True, methods=['delete'], url_path=r'quitar_item/(?P<prod_id>\d+)')
    def quitar_item(self, request, pk=None, prod_id=None):
        """Elimina un producto específico del carrito."""
        carrito = self.get_object()
        item = get_object_or_404(DetalleCarrito, id_carrito=carrito, id_producto_id=prod_id)
        item.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=['post'])
    def vaciar(self, request, pk=None):
        """Elimina todos los items del carrito."""
        carrito = self.get_object()
        carrito.detalles.all().delete()
        return Response({'detail': 'Carrito vaciado.'}, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'])
    def confirmar(self, request, pk=None):
        """
        Convierte el carrito en una OrdenCompra.
        - Valida stock de cada item.
        - Crea la orden y sus DetalleOrden.
        - Descuenta stock.
        - Marca el carrito como 'pendiente'.
        """
        carrito = self.get_object()
        items   = carrito.detalles.select_related('id_producto').all()

        if not items.exists():
            return Response(
                {'detail': 'El carrito está vacío.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Validar stock
        for item in items:
            if item.cantidad > item.id_producto.stock:
                return Response(
                    {'detail': f"Stock insuficiente para '{item.id_producto.nombre}'. "
                               f"Disponible: {item.id_producto.stock}"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        # Crear orden
        total = sum(item.subtotal for item in items)
        orden = OrdenCompra.objects.create(
            id_usuario=carrito.id_usuario,
            total=total,
        )

        # Crear detalles y descontar stock
        for item in items:
            DetalleOrden.objects.create(
                id_orden=orden,
                id_producto=item.id_producto,
                cantidad=item.cantidad,
                precio_unitario=item.id_producto.precio,
            )
            item.id_producto.stock -= item.cantidad
            item.id_producto.save()

        carrito.estado = 'pendiente'
        carrito.save()

        return Response(OrdenCompraSerializer(orden).data, status=status.HTTP_201_CREATED)


class DetalleCarritoViewSet(viewsets.ModelViewSet):
    """
    CRUD completo para DetalleCarrito.

    GET    /api/detalle-carrito/       → listar
    POST   /api/detalle-carrito/       → crear
    GET    /api/detalle-carrito/{id}/  → detalle
    PUT    /api/detalle-carrito/{id}/  → actualizar
    PATCH  /api/detalle-carrito/{id}/  → actualizar parcial
    DELETE /api/detalle-carrito/{id}/  → eliminar
    """
    permission_classes = [IsAuthenticated, IsOwnerOrAdmin]
    queryset = DetalleCarrito.objects.select_related('id_carrito', 'id_producto').all()
    serializer_class = DetalleCarritoSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        if getattr(user, 'rol', None) == 'administrador':
            return qs
        return qs.filter(id_carrito__id_usuario=user)

    def perform_create(self, serializer):
        carrito = serializer.validated_data['id_carrito']

        if (
            getattr(self.request.user, 'rol', None) != 'administrador'
            and carrito.id_usuario != self.request.user
        ):
            raise PermissionDenied(
                'No podés agregar productos al carrito de otro usuario.'
            )
        serializer.save()

class OrdenCompraViewSet(viewsets.ModelViewSet):
    """
    CRUD completo para OrdenCompra.

    GET    /api/ordenes/       → listar todas
    POST   /api/ordenes/       → crear manualmente
    GET    /api/ordenes/{id}/  → detalle con items
    PATCH  /api/ordenes/{id}/  → actualizar
    DELETE /api/ordenes/{id}/  → eliminar
    GET    /api/ordenes/?usuario=id → filtrar por usuario
    """

    permission_classes = [IsAuthenticated, IsOwnerOrAdmin]
    queryset = OrdenCompra.objects.select_related('id_usuario').prefetch_related(
        'detalles__id_producto'
    ).all()
    serializer_class = OrdenCompraSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        if getattr(user, 'rol', None) == 'administrador':
            usuario = self.request.query_params.get('usuario')
            if usuario:
                return qs.filter(id_usuario=usuario)
            return qs
        return qs.filter(id_usuario=user)

    def perform_create(self, serializer):
        if getattr(self.request.user, 'rol', None) == 'administrador' and 'id_usuario' in serializer.validated_data:
            serializer.save()
        else:
            serializer.save(id_usuario=self.request.user)

    #  Ver el detalle completo de una compra específica con sus productos
    def retrieve(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = self.get_serializer(instance)
        
        detalles = instance.detalles.all()
        detalles_data = []
        for d in detalles:
            detalles_data.append({
                "id_detalle": d.id_detalle,
                "id_producto": d.id_producto_id,
                "nombre_producto": d.id_producto.nombre if d.id_producto else "Producto Eliminado o no disponible",
                "cantidad": d.cantidad,
                "precio_unitario": str(d.precio_unitario),
                "subtotal": str(d.subtotal)
            })
            
        respuesta = {
            "orden": serializer.data,
            "items_comprados": detalles_data
        }
        return Response(respuesta, status=status.HTTP_200_OK)


class DetalleOrdenViewSet(viewsets.ModelViewSet):
    """
    CRUD completo para DetalleOrden.

    GET    /api/detalle-orden/       → listar
    POST   /api/detalle-orden/       → crear
    GET    /api/detalle-orden/{id}/  → detalle
    PUT    /api/detalle-orden/{id}/  → actualizar
    PATCH  /api/detalle-orden/{id}/  → actualizar parcial
    DELETE /api/detalle-orden/{id}/  → eliminar
    """
    permission_classes = [IsAuthenticated, IsOwnerOrAdmin]
    queryset = DetalleOrden.objects.select_related('id_orden', 'id_producto').all()
    serializer_class = DetalleOrdenSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        if getattr(user, 'rol', None) == 'administrador':
            return qs
        return qs.filter(id_orden__id_usuario=user)
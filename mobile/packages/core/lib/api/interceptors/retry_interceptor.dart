import 'package:dio/dio.dart';

class RetryInterceptor extends Interceptor {
  final Dio dio;
  final int maxRetries;
  RetryInterceptor({required this.dio, this.maxRetries = 3});

  @override
  void onError(DioException err, ErrorInterceptorHandler handler) async {
    final shouldRetry = err.type == DioExceptionType.connectionError ||
        err.type == DioExceptionType.sendTimeout ||
        err.type == DioExceptionType.receiveTimeout;
    final retries = (err.requestOptions.extra['retries'] as int?) ?? 0;
    if (shouldRetry && retries < maxRetries) {
      await Future.delayed(Duration(milliseconds: 300 * (retries + 1)));
      final opts = err.requestOptions..extra['retries'] = retries + 1;
      try {
        final res = await dio.fetch(opts);
        return handler.resolve(res);
      } catch (_) {}
    }
    handler.next(err);
  }
}

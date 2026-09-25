import 'package:dio/dio.dart';

class PayrollApi {
  final Dio dio;
  PayrollApi(this.dio);
  Future<Response> myPayslip({String? period}) => dio.get('/payroll/payslips/me', queryParameters: {if (period != null) 'period': period});
  Future<Response> runs() => dio.get('/payroll/runs');
}

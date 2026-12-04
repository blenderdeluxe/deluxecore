// Prueba minima: crear instancia y listar dispositivos Vulkan
#include <stdio.h>
#include <string.h>
#include <vector>
#include <vulkan/vulkan.h>

int main() {
  VkApplicationInfo app{VK_STRUCTURE_TYPE_APPLICATION_INFO};
  app.pApplicationName = "probe";
  app.apiVersion = VK_API_VERSION_1_1;

  VkInstanceCreateInfo ci{VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO};
  ci.pApplicationInfo = &app;
  VkInstance inst = VK_NULL_HANDLE;
  VkResult r = vkCreateInstance(&ci, nullptr, &inst);
  if (r != VK_SUCCESS) {
    printf("vkCreateInstance fallo: %d\n", r);
    return 1;
  }
  uint32_t n = 0;
  vkEnumeratePhysicalDevices(inst, &n, nullptr);
  std::vector<VkPhysicalDevice> devs(n);
  vkEnumeratePhysicalDevices(inst, &n, devs.data());
  printf("dispositivos: %u\n", n);
  for (uint32_t i = 0; i < n; i++) {
    VkPhysicalDeviceProperties p{};
    vkGetPhysicalDeviceProperties(devs[i], &p);
    printf("  [%u] %s | api %u.%u.%u | tipo %d\n", i, p.deviceName,
                VK_VERSION_MAJOR(p.apiVersion), VK_VERSION_MINOR(p.apiVersion),
                VK_VERSION_PATCH(p.apiVersion), (int)p.deviceType);
    uint32_t qn = 0;
    vkGetPhysicalDeviceQueueFamilyProperties(devs[i], &qn, nullptr);
    std::vector<VkQueueFamilyProperties> q(qn);
    vkGetPhysicalDeviceQueueFamilyProperties(devs[i], &qn, q.data());
    for (uint32_t j = 0; j < qn; j++)
      if (q[j].queueFlags & VK_QUEUE_COMPUTE_BIT)
        printf("      cola %u: compute, %u colas\n", j, q[j].queueCount);
  }
  vkDestroyInstance(inst, nullptr);
  return n > 0 ? 0 : 2;
}
